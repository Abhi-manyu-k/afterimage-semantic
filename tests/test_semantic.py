import unittest
from common import init, t, root
from memory import Memory, size, V
from legacy_audit import pack, unpack
from legacy.learner import Learner
from protect import Guard
from live import adapters
from online import sequential
from score_lm import score
from features import unit


class TestAdapter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init()
        cls.path = root / "weights/online.safetensors"
        cls.m, _, _ = adapters(cls.path)

    def test_budget(self):
        old = Learner()
        tensors = pack(old.state_dict())
        b = sum(v.nbytes for v in tensors.values())
        self.assertEqual(size(self.m), 1883984)
        self.assertEqual(b + size(self.m) + Guard().table.nbytes, 7692380)
        self.assertLessEqual(b + size(self.m) + Guard().table.nbytes, old.size())
        self.assertEqual(self.m.seen.tolist(), [15000, 124876])

    def test_symmetric_packing(self):
        m = Learner()
        a = t.randn_like(m.bank.free)
        m.bank.free.copy_(a + a.mT)
        decoded = unpack(pack(m.state_dict()))
        self.assertTrue(t.equal(m.bank.free, decoded.bank.free))
        m.bank.free[0, 2, 4] += 1
        with self.assertRaises(AssertionError):
            pack(m.state_dict())

    def test_logits(self):
        logits = t.randn(8, 128)
        base, top = logits.topk(16, 1)
        y = t.tensor([int(top[0, 1]), 1, 2, 3, 4, 5, 6, 7])
        d = dict(
            base=base,
            top=top,
            y=y,
            logz=logits.logsumexp(1),
            gold=logits[t.arange(8), y],
        )
        delta = t.randn_like(base)
        _, nll = score(d, delta)
        ref = -logits.scatter_add(1, top, delta).log_softmax(1)[t.arange(8), y]
        t.testing.assert_close(nll, ref)

    def test_step_reveal(self):
        m = Memory()
        m.observe(unit(t.randn(1000, 576)))
        x = unit(t.randn(1, 576))
        d = dict(
            x=x,
            top=t.arange(16)[None, :],
            base=t.arange(16).float()[None, :],
            logz=t.tensor([16.0]),
            y=t.tensor([0]),
        )
        m.synapses.fill_(65535)
        self.assertEqual(sequential(m, d), 0)
        self.assertEqual(int(m.seen[1]), 1)
        self.assertGreater(float(m.change(d)[0, 0]), 0)
        self.assertEqual(size(m), size(self.m))
        self.assertEqual(int(m.global_evidence[0, 0]), 1)

    def test_guard_chronology(self):
        g = Guard(t.zeros(1, dtype=t.uint32))
        top = list(range(16))
        self.assertEqual(g.choose(top, 7, 5), (7, False))
        self.assertEqual(g.choose(top, 6, 6), (6, False))
        self.assertEqual(g.choose(top, 8, 8), (6, True))
        self.assertEqual(g.choose(top, 4), (6, True))
        with self.assertRaises(BufferError):
            g.choose(list(range(1, 17)), 8, 8)

    def test_readout(self):
        z = self.m.code(t.randn(4, 576))
        self.assertEqual(tuple((z @ self.m.readout.float().T).shape), (4, 150))
        self.assertTrue(t.isfinite(z).all())
        ids = self.m.synapses.int()
        self.assertTrue(((ids < V) | (ids == 65535)).all())
        self.assertEqual(len(self.m.book.proto), 640)
        self.assertEqual(self.m.global_evidence.shape[1], V)


if __name__ == "__main__":
    unittest.main()
