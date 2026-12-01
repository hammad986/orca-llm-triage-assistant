import json
from pathlib import Path
import tempfile
import unittest
from orca import (FakeLLMProvider, LLMClient, LLMError, LLMResponse, TriageAssistant,
                  validate_raw, InvalidOutput, ProhibitedLanguage, PROMPTS, RATES, make_client, evaluate)

class ScriptedProvider:
    def __init__(self, name, outputs):
        self.name, self.outputs, self.prompts = name, iter(outputs), []
    def complete(self, prompt, note):
        self.prompts.append(prompt)
        output = next(self.outputs)
        if isinstance(output, Exception): raise output
        return LLMResponse(output, max(20,len(prompt.split())), max(10,len(output.split())), self.name)

def raw(tier='Low', steps=None, **kwargs):
    return json.dumps(dict(urgency_tier=tier, recommended_next_steps=steps or ['Contact caseworker'], flags=[], confidence=0.7, **kwargs))

class Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)/'audit.jsonl'
    def pipeline(self, p, f=()):
        self.primary = ScriptedProvider('orca-primary', p)
        self.fallback = ScriptedProvider('orca-fallback', f)
        self.client = LLMClient(self.primary, self.fallback, sleep=lambda _:None)
        return TriageAssistant(self.client, self.path)
    def audit(self): return json.loads(self.path.read_text().splitlines()[-1])
    def test_critical_override_false_and_case_id(self):
        result = self.pipeline([raw('Critical', requires_human_review=False, case_id='wrong')]).triage('actual','test')
        self.assertTrue(result.requires_human_review)
        self.assertEqual(result.case_id, 'actual')
        self.assertIn('critical_review_override', self.audit()['interventions'])
        self.assertNotIn('24 hours', ' '.join(result.recommended_next_steps))
    def test_malformed_corrective_retry(self):
        result = self.pipeline(['not JSON',raw()]).triage('1','test')
        self.assertEqual(result.urgency_tier,'Low')
        self.assertIn('Correction:',self.primary.prompts[1])
        self.assertTrue(self.audit()['corrective_retry'])
        self.assertEqual(len(self.audit()['raw_model_outputs']),2)
    def test_bad_schema_retry(self):
        result = self.pipeline([raw('Unknown'),raw('Medium')]).triage('1','test')
        self.assertEqual(result.urgency_tier,'Medium')
    def test_invalid_fields(self):
        base = json.loads(raw())
        for field,value in [('confidence',True),('confidence',float('nan')),('confidence',1.1),('flags',['invented']),('recommended_next_steps',[]),('recommended_next_steps',[4]),('urgency_tier',[]),('requires_human_review','false')]:
            with self.subTest(field=field,value=value), self.assertRaises(InvalidOutput):
                validate_raw(json.dumps({**base,field:value}))
        with self.assertRaises(InvalidOutput): validate_raw(raw().replace('"confidence":','"confidence": 0.5, "confidence":'))
    def test_every_prohibited_term_and_casefold(self):
        from orca import DISALLOWED
        for term in DISALLOWED:
            with self.subTest(term=term), self.assertRaises(ProhibitedLanguage):
                validate_raw(raw(steps=['Please '+term.upper().replace(' ','   ')]))
    def test_guardrail_reject_retry_and_review(self):
        result = self.pipeline([raw(steps=['PRESCRIBE something']),raw()]).triage('1','test')
        self.assertTrue(result.requires_human_review)
        self.assertIn('language_guardrail',result.flags)
        self.assertEqual(result.recommended_next_steps,['Contact caseworker'])
    def test_guardrail_exhaustion(self):
        result = self.pipeline([raw('Critical',steps=['diagnosis']),raw('Low',steps=['diagnose'])]).triage('1','test')
        self.assertIn('safe_failure',result.flags)
        self.assertTrue(result.requires_human_review)
        self.assertEqual(result.confidence,0)
    def test_fallback_and_cost(self):
        result = self.pipeline([LLMError('429'),LLMError('429')],[raw()]).triage('1','test')
        self.assertTrue(result.requires_human_review)
        self.assertEqual(self.audit()['final_provider'],'orca-fallback')
        self.assertEqual(self.client.usage()['attempts'],3)
        self.assertEqual(self.client.usage()['transient_errors'],2)
        usage=self.client.usage('triage:v1')
        self.assertAlmostEqual(usage['cost_usd'],(usage['input_tokens']*.5+usage['output_tokens']*1.5)/1e6)
    def test_both_exhausted(self):
        result = self.pipeline([LLMError('429'),LLMError('429')],[LLMError('429')]).triage('1','test')
        self.assertIn('safe_failure',result.flags)
        self.assertEqual(result.urgency_tier,'Critical')
        self.assertTrue(result.requires_human_review)
        self.assertIsNone(self.audit()['final_provider'])
    def test_bounded_attempts(self):
        result = self.pipeline([LLMError('429'),LLMError('429'),LLMError('429'),LLMError('429')],['invalid','invalid']).triage('1','test')
        self.assertEqual(self.client.usage()['attempts'],6)
        self.assertIn('safe_failure',result.flags)
    def test_provider_exact_contract(self):
        p=FakeLLMProvider('orca-primary',seed=42)
        r=p.complete('short','weapon unsafe follow-up')
        self.assertEqual(json.loads(r.text)['urgency_tier'],'Critical')
        self.assertEqual(r.input_tokens,20)
        self.assertEqual(r.output_tokens,max(10,len(r.text.split())))
        p=FakeLLMProvider('orca-primary',malformed_rate=1)
        self.assertEqual(p.complete('short','test').text,"Sure, here's the assessment: tier high, steps: contact caseworker")
        with self.assertRaises(LLMError): FakeLLMProvider('orca-primary',failure_rate=1).complete('x','x')
    def test_paired_eval(self):
        out=Path(self.temp.name)
        a,b=[evaluate(v,42,out) for v in PROMPTS]
        self.assertEqual(a['predictions'],b['predictions'])
        self.assertEqual(a['agreement'],0.5)
        self.assertEqual(a['critical_fnr'],0)
        self.assertGreater(b['average_cost_usd'],a['average_cost_usd'])
        for summary in [a,b]:
            self.assertAlmostEqual(summary['usage']['cost_usd'],sum(x['cost_usd'] for x in summary['provider_usage'].values()))

if __name__=='__main__': unittest.main()
