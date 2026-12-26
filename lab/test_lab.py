import unittest
from lab.portfolio import replay, impact
from demo.build import scenario, CATALOG, request, recommend_route

class Portfolio(unittest.TestCase):
    def test_drafts(self):
        for case,name in [('summary','Small'),('variance','Medium'),('offline','Reserve')]:
            self.assertEqual(replay(case)['events'][-1][1],name)

    def test_replan(self):
        r=replay('hidden')
        self.assertEqual([e[0] for e in r['events']].count('plan'),2)
        self.assertAlmostEqual(sum(e[2] for e in r['events']),.105)
        self.assertEqual(r['answer'],replay('variance')['answer'])
        self.assertIn('+$25,000',r['answer'])

    def test_hold(self):
        for k in ('missing','exhausted'):
            self.assertFalse(replay(k)['accepted'])
            self.assertNotIn('answer',replay(k))
        self.assertTrue(replay('summary')['accepted'])

    def test_change(self):
        for k,count in zip(('prompt','upgrade','new','policy','fallback','dependency'),(300,200,100,0,100,0)):
            r=impact(k)
            self.assertEqual(r['component_runs'],count)
            self.assertIn('release',r['workflow_scope'])
            self.assertGreater(r['integration_runs'],0)
        self.assertIn(('draft','Reserve'),impact('fallback')['retest_pairs'])

    def test_original(self):
        for n,net in [(10000,-154.64),(100000,253.6)]:
            self.assertAlmostEqual(scenario(n,90,200)['net'],net)
        for n,mode in [(39682,'fixed'),(39683,'selective')]:
            self.assertEqual(recommend_route(CATALOG,[(request('medium'),n),
              (request('high'),1)],extra_pair_cost=200)['mode'],mode)
