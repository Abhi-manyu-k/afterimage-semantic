import unittest
from common import init, t, root
from compose import design, synthesize
from features import unit
from stable import Stable, CAP, coordinates, logits
from live import adapters
from memory import size


class StableTest(unittest.TestCase):
    def setUp(self):
        init()
        self.m, _, _ = adapters(root / "weights/stable.safetensors")

    def test_budget_and_expansion(self):
        expanded, _, _ = adapters(root / "weights/expanded.safetensors")
        self.assertEqual(size(expanded), 1882305)
        self.assertEqual(size(self.m), size(expanded))
        self.assertTrue(t.equal(self.m.readout[:150], expanded.readout[:150]))
        self.assertEqual(int(expanded.occupied.sum()), CAP)
        self.assertEqual(len(set(expanded.labels())), CAP)
        self.assertEqual(self.m.labels()[:150], expanded.labels()[:150])
        self.assertTrue(t.isfinite(expanded.shift).all())

    def test_stability_under_learning(self):
        x, z = unit(t.randn(2, 12, 576))
        before = self.m.scores(x, z)
        proto = self.m.book.proto.clone()
        self.m.observe(unit(t.randn(128, 576)))
        self.assertFalse(t.equal(proto, self.m.book.proto))
        self.assertTrue(t.equal(before, self.m.scores(x, z)))
        self.assertTrue(t.isneginf(before[:, 150:]).all())

    def test_expansion_keeps_old_logits(self):
        x, z = unit(t.randn(2, 12, 576))
        before = self.m.scores(x, z)
        a, b = unit(t.randn(2, 4, 3, 576))
        self.m.add_cohort(a, b, method="portable")
        after = self.m.scores(x, z)
        self.assertTrue(t.equal(before[:, :150], after[:, :150]))
        self.assertTrue(t.isfinite(after[:, 150:154]).all())
        with self.assertRaises(ValueError):
            self.m.add_cohort(a, b)

    def test_malformed_writes(self):
        with self.assertRaises(ValueError):
            self.m.name_slots(150, ["x" * 65])
        with self.assertRaises(ValueError):
            self.m.name_slots(0, ["duplicate"])
        with self.assertRaises(ValueError):
            self.m.enroll([0], t.zeros(1, 577).half())
        with self.assertRaises(ValueError):
            self.m.enroll([CAP], t.zeros(1, 577).half())
        with self.assertRaises(ValueError):
            self.m.enroll([150, 150], t.zeros(2, 577).half())

    def test_compilation_matches_direct_metric(self):
        a, b = unit(t.randn(2, 4, 5, 576))
        h = self.m.make_rows(a, b, "support")
        s = coordinates(a, b)
        z = s - s.mean(1, keepdim=True)
        cov = z.flatten(0, 1).T @ z.flatten(0, 1)
        vals, u = t.linalg.eigh(cov / cov.diag().mean())
        op = (u * (vals.clamp(min=0) + 0.5).rsqrt()) @ u.T
        centered = (s - s.mean((0, 1))) @ op
        direct = unit(unit(centered).mean(1))
        x = unit(t.randn(40, 576))
        expected = ((x - s.mean((0, 1))) @ op) @ direct.T / centered.norm(dim=-1).mean()
        t.testing.assert_close(logits(x, h), expected, rtol=0.001, atol=0.0002)

    def test_missing_compositions(self):
        seen = t.arange(36)
        seen = (seen // 6 + seen % 6) % 3 != 0
        data = design()
        support = data[seen, None]
        reconstructed = synthesize(support, seen)
        t.testing.assert_close(
            reconstructed[~seen, 0], unit(data[~seen]), atol=1e-5, rtol=1e-5
        )
        self.assertEqual(int(seen.sum()), 24)
        self.assertIsInstance(self.m, Stable)
