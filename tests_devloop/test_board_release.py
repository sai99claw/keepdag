"""The board shows a release pause on every page and a group's held or superseded release."""

import html
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from loop_harness import LoopCase, git  # noqa: E402


class T192Acceptance(LoopCase):
    """Ticket #192: release pause banner on every tab; 暫緩 / 被取代 for a group's release."""

    BANNER = ("發版暫停中(pause 1,%s 起,由 tester,原因:owner <b>waits</b>):"
              "落地照常,發版記為暫緩;actl release resume 只發最新一次落地")

    def setUp(self):
        super().setUp()
        for key in [k for k in self.env if k.startswith("DEVLOOP_")]:
            del self.env[key]

    # ------------------------------------------------------------ helpers

    def paused_fixture(self):
        """Pause releases with the real command; land g1 (held) and g2 (superseded). Returns the pause's at."""
        res = self.run_py("release_switch.py", "pause", "--reason", "owner <b>waits</b>", "--by", "tester",
                          timeout=60)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        with open(os.path.join(self.pool_path, "release.json")) as fh:
            at = json.load(fh)["paused"]["at"]
        sha = git(self.proj, "rev-parse", "main").strip()
        for n, gid, release in ((1, "g1", "held"), (2, "g2", "superseded")):
            git(self.proj, "branch", "int/%s" % gid, sha)
            self.add(n, state="landed", group=gid, landed_sha=sha)
            g = {"id": gid, "state": "landed", "landed_sha": sha, "branch": "int/%s" % gid,
                 "members": [str(n)], "release": release}
            self.pool.update(lambda tx, g=g: tx.put_group(g), "test: landed %s" % gid)
        return at

    @staticmethod
    def group_row_last_cell(page, gid):
        at = page.find("<tr><td>%s</td>" % gid)
        if at < 0:
            return None
        row = page[at:page.find("</tr>", at)]
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        return cells[-1] if cells else None

    # ------------------------------------------------------------ cases

    def test_item1_banner_on_every_page_between_metrics_and_tabs(self):
        import board
        from core.config import Config
        at = self.paused_fixture()
        want = self.BANNER % at
        queries = [{"tab": t} for t in ("decide", "live", "tickets", "dag", "tokens", "host")]
        queries += [{"ticket": "1"}, {"group": "g1"}]
        for query in queries:
            with self.subTest(query=query):
                page = board.render(Config(self.proj), self.snap(), query=query)
                self.assertEqual(page.count('id="release-paused"'), 1, "banner count on %s" % query)
                b = page.index('id="release-paused"')
                self.assertIn("四個指標", page)
                self.assertIn('<nav class="tabs"', page)
                self.assertLess(page.index("四個指標"), b)
                self.assertLess(b, page.index('<nav class="tabs"'))
                start = page.rfind("<p", 0, b)
                self.assertGreaterEqual(start, 0)
                self.assertTrue(re.match(r"<p\s", page[start:]), page[start:b + 20])
                end = page.index("</p>", b)
                text = html.unescape(re.sub(r"<[^>]+>", "", page[start:end + len("</p>")]))
                self.assertEqual(text, want)
                self.assertNotIn("<b>waits</b>", page)

    def test_item2_held_and_superseded_labels(self):
        import board
        from core.config import Config
        self.paused_fixture()
        page = board.render(Config(self.proj), self.snap(), query={"tab": "tickets", "done": "1"})
        self.assertEqual(self.group_row_last_cell(page, "g1"), "暫緩")
        self.assertEqual(self.group_row_last_cell(page, "g2"), "被取代")
        self.assertIn("<dt>發版</dt><dd>暫緩</dd>", board.render_group_detail(self.snap(), "g1"))
        self.assertIn("<dt>發版</dt><dd>被取代</dd>", board.render_group_detail(self.snap(), "g2"))


if __name__ == "__main__":
    unittest.main()
