import json
import subprocess
import unittest
from unittest.mock import Mock, call

import panorama_agent as app

DATA = dict(price=45000, h24=46000, l24=44000, vr1h=1.2, vr15=0.9,
            funding=0.0001, e20=45100, e50=45200, e20_4h=45500,
            e50_4h=45800, reading="延续(空)")
GOOD = json.dumps(dict(reading="延续(空)", reasons="价格低于1小时均线", advice="关注低点"))


class AgentTests(unittest.TestCase):
    def test_codex_first(self):
        run = Mock(return_value=GOOD)
        result = app.analyze(DATA, run)
        self.assertEqual(result["source"], "Codex")
        self.assertEqual(result["price"], DATA["price"])
        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args.args[0], "Codex")

    def test_fallback(self):
        for failure in [FileNotFoundError(), subprocess.TimeoutExpired("codex", 45),
                        subprocess.CalledProcessError(1, "codex"), "{}", "bad",
                        GOOD.replace("advice", "source")]:
            with self.subTest(failure=failure):
                run = Mock(side_effect=[failure, GOOD])
                self.assertEqual(app.analyze(DATA, run)["source"], "Hermes")
                self.assertEqual([c.args[0] for c in run.call_args_list], ["Codex", "Hermes"])
                self.assertEqual(run.call_args_list[0].args[1], run.call_args_list[1].args[1])

    def test_failure(self):
        with self.assertRaises(RuntimeError):
            app.analyze(DATA, Mock(return_value="null"))

    def test_bad_data(self):
        run = Mock()
        for extra in [dict(price=True), dict(vr15=float("nan")), dict(prompt="other"),
                      dict(reading="other"), dict(e50=None), dict(price=-3)]:
            with self.assertRaises(ValueError):
                app.analyze(DATA | extra, run)
        run.assert_not_called()

    def test_page(self):
        for name in ["scripts/panorama_html.py", "web/panorama.html"]:
            page = (app.ROOT / name).read_text(encoding="utf8")
            self.assertEqual(page.count("updAll(true);"), 1)
            self.assertIn("setInterval(updAll, 60000)", page)
            self.assertNotIn("setInterval(loadAnalysis", page)
            self.assertIn("/api/analysis", page)


if __name__ == "__main__":
    unittest.main()
