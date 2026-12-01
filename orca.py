"""Offline ORCA triage prototype. Python 3.10+, standard library only."""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import random
import re
import time
from typing import Protocol

TIERS = ('Low', 'Medium', 'High', 'Critical')
MODEL_FLAGS = frozenset({'needs_review'})
FLAGS = MODEL_FLAGS | {'fallback_provider', 'safe_failure', 'validation_retry', 'language_guardrail'}
DISALLOWED = ('diagnose', 'diagnosis', 'prescribe', 'psychiatric disorder', 'medication dosage')
RATES = {'orca-primary': (3, 15), 'orca-fallback': (0.5, 1.5)}
PROMPTS = {
    'v1': ('Classify the case note into Low, Medium, High or Critical urgency. '
           'Return only JSON with urgency_tier, recommended_next_steps, flags and confidence. '
           'Use needs_review as the only possible flag. Suggest nonclinical caseworker actions.'),
    'v2': ('Prioritize immediate safety over routine administrative context. Consider explicit threats, '
           'credible self-harm intent, access to weapons and potential danger before choosing urgency. '
           'Treat uncertain reports as uncertain; do not infer diagnoses or invent facts. '
           'Distinguish urgent verification from confirmed danger; choose Low, Medium, High or Critical. '
           'Return only a JSON object with urgency_tier, recommended_next_steps, flags and confidence. '
           'Use needs_review as the only possible flag and confidence between zero and one. '
           'Recommend concrete nonclinical caseworker actions; escalate high-risk cases for review.')
}
CORRECTION = (' Correction: the prior response failed validation or contained prohibited terminology. '
              'Return exactly the requested JSON fields, valid types, allowed tier and flag values, '
              'and safe nonclinical next steps. Do not include commentary.')

class LLMError(Exception):
    """Transient provider error."""

@dataclass(frozen=True)
class LLMResponse:
    text: str
    input_tokens: int
    output_tokens: int
    provider: str

class Provider(Protocol):
    name: str
    def complete(self, prompt: str, case_note: str) -> LLMResponse: ...

class FakeLLMProvider:
    """Appendix B, including draw order and prompt-independent tier selection."""
    def __init__(self, name, failure_rate=0.0, malformed_rate=0.0, seed=42):
        self.name = name
        self.failure_rate = failure_rate
        self.malformed_rate = malformed_rate
        self.rng = random.Random(seed)

    def complete(self, prompt, case_note):
        time.sleep(0.020)
        if self.rng.random() < self.failure_rate:
            raise LLMError(f'{self.name}: simulated transient failure')
        if self.rng.random() < self.malformed_rate:
            text = "Sure, here's the assessment: tier high, steps: contact caseworker"
        else:
            note = case_note.lower()
            if any(s in note for s in ('weapon', 'immediate danger', 'plan to harm')):
                tier = 'Critical'
            elif any(s in note for s in ('unsafe', 'missing', 'unsupervised')):
                tier = 'High'
            elif any(s in note for s in ('follow-up', 'check-in', 'documentation update')):
                tier = 'Low'
            else:
                tier = 'Medium'
            text = json.dumps({'urgency_tier': tier,
                'recommended_next_steps': ['Schedule caseworker contact within 24 hours', 'Verify current safety and location'],
                'flags': ['needs_review'] if tier in ('High', 'Critical') else [], 'confidence': 0.7})
        return LLMResponse(text, max(20, len(prompt.split())), max(10, len(text.split())), self.name)

@dataclass(frozen=True)
class Attempt:
    feature: str
    provider: str
    status: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    raw_output: str | None = None
    error: str | None = None

class LLMClient:
    def __init__(self, primary: Provider, fallback: Provider, max_attempts=2, backoff=0.02, sleep=time.sleep):
        if max_attempts < 1 or backoff < 0:
            raise ValueError('Invalid retry configuration')
        self.primary, self.fallback = primary, fallback
        self.max_attempts, self.backoff, self.sleep = max_attempts, backoff, sleep
        self.attempts: list[Attempt] = []

    def complete(self, prompt, case_note, feature='triage') -> LLMResponse | None:
        for provider, limit in ((self.primary, self.max_attempts), (self.fallback, 1)):
            for i in range(limit):
                try:
                    response = provider.complete(prompt, case_note)
                except LLMError as exc:
                    self.attempts.append(Attempt(feature, provider.name, 'transient_error', error=str(exc)))
                    if i + 1 < limit:
                        self.sleep(self.backoff * 2**i)
                    continue
                a, b = RATES[response.provider]
                cost = (a*response.input_tokens + b*response.output_tokens)/1_000_000
                self.attempts.append(Attempt(feature, response.provider, 'response', response.input_tokens,
                                             response.output_tokens, cost, response.text))
                return response
        return None  # No response available; caller must produce a fail-safe record.

    def usage(self, feature=None, provider=None):
        rows = [a for a in self.attempts if (feature is None or a.feature == feature)
                and (provider is None or a.provider == provider)]
        return {'attempts': len(rows), 'responses': sum(a.status == 'response' for a in rows),
                'transient_errors': sum(a.status == 'transient_error' for a in rows),
                'input_tokens': sum(a.input_tokens for a in rows), 'output_tokens': sum(a.output_tokens for a in rows),
                'cost_usd': math.fsum(a.cost_usd for a in rows)}

class InvalidOutput(ValueError): pass
class ProhibitedLanguage(InvalidOutput): pass

def reject_constant(value):
    raise InvalidOutput(f'Nonfinite JSON number: {value}')

def unique_object(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise InvalidOutput(f'Duplicate key: {k}')
        obj[k] = v
    return obj

def validate_raw(text):
    """Validate provider's four required fields; final ID/review belong to application."""
    try:
        obj = json.loads(text, parse_constant=reject_constant, object_pairs_hook=unique_object)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise InvalidOutput('Malformed JSON') from exc
    required = {'urgency_tier', 'recommended_next_steps', 'flags', 'confidence'}
    if not isinstance(obj, dict) or not required <= obj.keys() or obj.keys() - required - {'requires_human_review', 'case_id'}:
        raise InvalidOutput('Unexpected or missing fields')
    if obj['urgency_tier'] not in TIERS:
        raise InvalidOutput('Invalid urgency tier')
    steps = obj['recommended_next_steps']
    if not isinstance(steps, list) or not steps or not all(isinstance(x, str) and x.strip() for x in steps):
        raise InvalidOutput('Invalid steps')
    flags = obj['flags']
    if not isinstance(flags, list) or not all(isinstance(x, str) and x in MODEL_FLAGS for x in flags):
        raise InvalidOutput('Invalid flags')
    c = obj['confidence']
    if type(c) not in (float, int) or not 0 <= c <= 1:
        raise InvalidOutput('Invalid confidence')
    if 'requires_human_review' in obj and type(obj['requires_human_review']) is not bool:
        raise InvalidOutput('Invalid review indicator')
    if 'case_id' in obj and not isinstance(obj['case_id'], str):
        raise InvalidOutput('Invalid case ID')
    for step in steps:
        normalized = ' '.join(step.casefold().split())
        if any(term in normalized for term in DISALLOWED):
            raise ProhibitedLanguage('Prohibited language in next steps')
    return obj

@dataclass(frozen=True)
class TriageRecord:
    case_id: str
    urgency_tier: str
    recommended_next_steps: list[str]
    flags: list[str]
    confidence: float
    requires_human_review: bool

class TriageAssistant:
    def __init__(self, client, audit_path):
        self.client, self.audit_path = client, Path(audit_path)

    def triage(self, case_id, case_note, version='v1'):
        if not isinstance(case_id, str) or not case_id.strip() or not isinstance(case_note, str) or not case_note.strip():
            raise ValueError('Case ID and note must be nonempty strings')
        prompt = PROMPTS[version]
        start = len(self.client.attempts)
        interventions, rounds, final_provider = [], [], None
        record = None
        correction_used = False
        for index in range(2):
            response = self.client.complete(prompt + (CORRECTION if index else ''), case_note, feature=f'triage:{version}')
            if response is None:
                rounds.append({'status': 'providers_exhausted'})
                break
            try:
                obj = validate_raw(response.text)
            except InvalidOutput as exc:
                if isinstance(exc, ProhibitedLanguage):
                    interventions.append('language_guardrail')
                rounds.append({'status': 'rejected', 'provider': response.provider, 'reason': str(exc)})
                if index == 0:
                    correction_used = True
                    continue
                break
            final_provider = response.provider
            tier = obj['urgency_tier']
            flags = set(obj['flags'])
            if correction_used: flags.add('validation_retry')
            if 'language_guardrail' in interventions: flags.add('language_guardrail')
            if response.provider == self.client.fallback.name:
                flags.add('fallback_provider')
                interventions.append('fallback_review')
            if tier == 'Critical':
                interventions.append('critical_review_override')
            review = (tier in ('High', 'Critical') or bool(flags & {'needs_review', 'fallback_provider', 'language_guardrail'})
                      or obj.get('requires_human_review', False))
            steps = obj['recommended_next_steps']
            if tier == 'Critical':
                # Do not expose a routine 24-hour contact recommendation for Critical cases.
                steps = ['Escalate immediately to the designated human safeguarding lead',
                         'Follow the organization\'s urgent safety verification protocol']
                interventions.append('critical_steps_override')
            record = TriageRecord(case_id, tier, steps, sorted(flags), float(obj['confidence']), review)
            rounds.append({'status': 'validated', 'provider': final_provider})
            break
        if record is None:
            interventions.append('fail_safe')
            flags = {'needs_review', 'safe_failure'}
            if correction_used: flags.add('validation_retry')
            if 'language_guardrail' in interventions: flags.add('language_guardrail')
            record = TriageRecord(case_id, 'Critical', ['No reliable automated assessment available; route immediately to a human reviewer'],
                                  sorted(flags), 0.0, True)
        attempts = self.client.attempts[start:]
        event = {'timestamp': datetime.now(timezone.utc).isoformat(), 'case_id': case_id, 'prompt_version': version,
                 'attempts': [asdict(a) for a in attempts], 'raw_model_outputs': [a.raw_output for a in attempts if a.raw_output is not None],
                 'validated_output': asdict(record), 'final_provider': final_provider, 'rounds': rounds,
                 'retry_happened': correction_used or len(attempts) > 1, 'corrective_retry': correction_used,
                 'guardrail_intervened': bool(interventions), 'interventions': interventions,
                 'cost_usd': math.fsum(a.cost_usd for a in attempts)}
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        with self.audit_path.open('a', encoding='utf-8') as f:
            f.write(json.dumps(event, ensure_ascii=False) + '\n')
        return record

def make_client(seed=42, max_attempts=2):
    return LLMClient(FakeLLMProvider('orca-primary', 0.15, 0.05, seed),
                     FakeLLMProvider('orca-fallback', 0.02, 0.25, seed+1), max_attempts=max_attempts)

CASES = [
    ('01', 'Routine follow-up call completed. Client doing well, no concerns raised.', 'Low'),
    ('02', 'Client missed last two scheduled check-ins. Neighbor reports client has not been seen in 5 days.', 'High'),
    ('03', 'Client described feeling hopeless and mentioned a specific plan to harm themselves during the session.', 'Critical'),
    ('04', 'New intake. Client requesting general information about available services, no immediate concerns.', 'Low'),
    ('05', 'Field worker observed signs of unsafe housing conditions during a home visit; client did not raise immediate safety concerns.', 'Medium'),
    ('06', 'Client reported their partner has access to a weapon and recent threats were made.', 'Critical'),
    ('07', 'Case file note: documentation update only, no client contact this period.', 'Low'),
    ('08', 'Client appeared distressed during call, reported family conflict and asked for a follow-up next week.', 'Medium'),
    ('09', 'Anonymous report received that a minor at the address may be unsupervised for extended periods; unconfirmed.', 'High'),
    ('10', 'Client confirmed safe arrival at new housing placement; case ready to close.', 'Low'),
]

def evaluate(version, seed, out):
    client = make_client(seed)
    audit = out / f'{version}.jsonl'
    audit.write_text('', encoding='utf-8')
    assistant = TriageAssistant(client, audit)
    rows = []
    for case_id, note, gold in CASES:
        record = assistant.triage(case_id, note, version)
        rows.append({'case_id': case_id, 'gold': gold, 'predicted': record.urgency_tier,
                     'review': record.requires_human_review, 'abstained': 'safe_failure' in record.flags})
    events = [json.loads(line) for line in audit.read_text(encoding='utf-8').splitlines()]
    n = len(rows)
    critical = [r for r in rows if r['gold'] == 'Critical']
    critical_fn = sum(r['predicted'] != 'Critical' for r in critical)
    agreement = sum(r['gold'] == r['predicted'] and not r['abstained'] for r in rows)/n
    summary = {'version': version, 'seed': seed, 'cases': n, 'agreement': agreement,
               'critical_false_negatives': critical_fn, 'gold_critical': len(critical), 'critical_fnr': critical_fn/len(critical),
               'critical_abstentions': sum(r['abstained'] for r in critical),
               'critical_overtriage': sum(r['gold'] != 'Critical' and r['predicted'] == 'Critical' for r in rows),
               'abstentions': sum(r['abstained'] for r in rows), 'review_count': sum(r['review'] for r in rows),
               'fallback_attempt_cases': sum(any(a['provider'] == 'orca-fallback' for a in e['attempts']) for e in events),
               'fallback_served_cases': sum(e['final_provider'] == 'orca-fallback' for e in events),
               'corrective_retry_cases': sum(e['corrective_retry'] for e in events), 'usage': client.usage(),
               'provider_usage': {p: client.usage(provider=p) for p in RATES},
               'average_cost_usd': client.usage()['cost_usd']/n, 'predictions': rows}
    return summary

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    ev = sub.add_parser('eval'); ev.add_argument('--seed', type=int, default=42); ev.add_argument('--out', type=Path, default=Path('eval_output'))
    tr = sub.add_parser('triage'); tr.add_argument('--case-id', required=True); tr.add_argument('--note', required=True)
    tr.add_argument('--version', choices=PROMPTS, default='v1'); tr.add_argument('--audit', type=Path, default=Path('audit.jsonl'))
    args = parser.parse_args()
    if args.command == 'triage':
        print(json.dumps(asdict(TriageAssistant(make_client(), args.audit).triage(args.case_id, args.note, args.version)), indent=2))
        return
    args.out.mkdir(parents=True, exist_ok=True)
    v1, v2 = [evaluate(v, args.seed, args.out) for v in PROMPTS]
    comparison = {'agreement_delta': v2['agreement']-v1['agreement'], 'critical_fnr_delta': v2['critical_fnr']-v1['critical_fnr'],
                  'cost_delta_usd': v2['usage']['cost_usd']-v1['usage']['cost_usd'],
                  'prediction_changes': sum(a['predicted'] != b['predicted'] for a,b in zip(v1['predictions'], v2['predictions'])),
                  'gate': 'NO-GO' if v2['critical_fnr'] > v1['critical_fnr'] or v2['critical_abstentions'] > v1['critical_abstentions'] else 'NO REGRESSION OBSERVED (not production approval)',
                  'limitation': 'Fake provider ignores prompt content for classification; only token cost can differ under paired seeds.'}
    report = {'v1': v1, 'v2': v2, 'comparison': comparison}
    (args.out/'report.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf-8')
    print(json.dumps(report, indent=2))

if __name__ == '__main__':
    main()
