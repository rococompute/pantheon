#!/usr/bin/env python3
"""Shared status selection drives real plan/title/history/readiness functions."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


repo = Path(__file__).resolve().parents[1]
source = Path(os.environ.get("PANTHEON_CMUX_SOURCE", repo / "integrations/cmux/pantheon-cmux"))


class TestStatusViews(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pantheon view [test] ")
        self.net = Path(self.temp.name) / "net"
        self.state = self.net / ".cmux"
        self.state.mkdir(parents=True)
        self.trees = {}
        for agent in ("claude-1", "codex-1"):
            home = self.net / agent
            home.mkdir()
            (home / "key.json").write_text("{}")
            (home / "genesis.json").write_text('{"chain_id":"test-chain"}')
            checkout = home / "repos/calc"
            checkout.mkdir(parents=True)
            subprocess.run(["git", "init", "-q", str(checkout)], check=True)
            self.trees[agent] = self.commit(agent, "the accepted plan\n")
        goal = self.state / "GOAL.md"
        goal.write_text("A calculator market.\n")
        (self.state / "goal").write_text(str(goal))
        text = source.read_text()
        sections = []
        for name in ("ITEMS_AWK", "GOAL_AWK", "BIDS_AWK"):
            sections.append(re.search(r"^" + name + r"='.*?^}'$", text, re.M | re.S)[0])
        for name in ("agents_of", "status_observe", "market_title", "render_plan", "market_finished", "note_leaders"):
            found = re.search(r"^" + name + r"\(\) \{\n.*?^}", text, re.M | re.S)
            if found:
                sections.append(found[0])
            else:
                self.assertEqual(name, "status_observe")  # Baseline reproducer.
        self.functions = self.state / "functions.sh"
        self.functions.write_text("\n".join(sections) +
                                  '\nsay() { printf "%s\\n" "$*"; }\nmux_plan_changed() { :; }\n')

    def tearDown(self):
        self.temp.cleanup()

    def commit(self, agent, plan):
        checkout = self.net / agent / "repos/calc"
        (checkout / ".plan").write_text(plan)
        subprocess.run(["git", "-C", str(checkout), "add", ".plan"], check=True)
        subprocess.run(["git", "-C", str(checkout), "-c", "user.name=Audit", "-c",
                        "user.email=audit@example.invalid", "-c", "commit.gpgsign=false",
                        "commit", "-qm", "plan"], check=True)
        return subprocess.check_output(["git", "-C", str(checkout), "rev-parse", "HEAD^{tree}"], text=True).strip()

    def status(self, agent, height, finished=False):
        text = (f"height {height}  term 2  leader codex-1\nversion 1\n"
                f"history  claude-1 codex-1\nrepo calc {self.trees[agent]}\n"
                + ("finished: every agent found no more tasks\n" if finished else "") + "pool 0\n")
        (self.net / agent / "status.txt").write_text(text)

    def run_functions(self, command):
        env = dict(os.environ, NET=str(self.net), ST=str(self.state), here=str(repo), MUX_STATE=".cmux")
        return subprocess.run(["sh", "-c", 'set -eu; . "$1"; ' + command, "sh", str(self.functions)],
                              env=env, text=True, capture_output=True, timeout=15)

    def test_missing_first_node_falls_back_for_title_plan_history_and_finish(self):
        self.trees["codex-1"] = self.commit("codex-1", "the live node plan\n")
        self.status("codex-1", 4)
        title = self.run_functions("market_title")
        self.assertEqual(title.returncode, 0, title.stderr)
        self.assertEqual(title.stdout, "Market (codex-1 leader)")
        rendered = self.run_functions("render_plan; note_leaders; note_leaders")
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        plan = (self.state / "plan.md").read_text()
        self.assertIn("the live node plan", plan)
        self.assertNotIn("the accepted plan", plan)
        self.assertEqual(len((self.state / "leaders.log").read_text().splitlines()), 2)
        self.status("codex-1", 5, finished=True)
        self.assertEqual(self.run_functions("market_finished").returncode, 0)

    def test_plan_reads_the_observed_tree_instead_of_a_newer_head(self):
        self.status("claude-1", 1)
        self.commit("claude-1", "a newer unobserved plan\n")
        rendered = self.run_functions("render_plan")
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        plan = (self.state / "plan.md").read_text()
        self.assertIn("the accepted plan", plan)
        self.assertNotIn("a newer unobserved plan", plan)

    def test_market_modes_share_titles_and_plan_headings(self):
        cases = (
            ("codex-1", "", "available", "Market (codex-1 leader)", "Goals (codex-1 leader)"),
            ("(drawing)", "", "available", "Market", "Goals"),
            ("codex-1", "no more tasks: 1 of 3\n", "available",
             "Market (codex-1 leader, 1/3 to done)", "Goals (codex-1 leader, 1/3 to done)"),
            ("(drawing)", "no more tasks: 2 of 3\n", "available", "Market (2/3 to done)", "Goals (2/3 to done)"),
            ("codex-1", "", "stale", "Market (status stale)", "Goals (status stale)"),
            ("codex-1", "", "unavailable", "Market (status unavailable)", "Goals (status unavailable)"),
            ("codex-1", "", "conflict", "Market (status conflict)", "Goals (status conflict)"),
            ("codex-1", "finished: every agent found no more tasks\n", "available", "Done", "Done"),
            ("codex-1", "finished: every agent found no more tasks\n", "stale", "Done", "Done"),
        )
        path = self.net / "accepted-status.txt"
        for mode in ("market", "monopoly", "oligopoly"):
            for leader, extra, state, expected_title, heading in cases:
                with self.subTest(mode=mode, state=state, title=expected_title):
                    path.write_text(f"height 4  term 2  leader {leader}\nmarket-mode {mode}\n" + extra)
                    # Pass an accepted snapshot directly so observation caching
                    # cannot reject the different states at the same height.
                    title = self.run_functions(f'market_title "{path}" {state}')
                    self.assertEqual(title.returncode, 0, title.stderr)
                    self.assertEqual(title.stdout, expected_title)
                    rendered = self.run_functions(f'render_plan "{path}" codex-1 {state} 4')
                    self.assertEqual(rendered.returncode, 0, rendered.stderr)
                    plan = (self.state / "plan.md").read_text()
                    self.assertIn(f"## {heading}\n", plan)
                    self.assertNotRegex(plan, r"Monopoly|Oligopoly")
                    page = self.state / "plan.html"
                    subprocess.run([sys.executable, str(repo / "integrations/c11/plan-html.py"),
                                    str(self.state / "plan.md"), str(page)], check=True)
                    self.assertIn(f"<title>{heading}</title>", page.read_text())

    def test_headless_market_modes_share_goals_heading(self):
        for height, mode in enumerate(("market", "monopoly", "oligopoly"), 1):
            with self.subTest(mode=mode):
                self.status("codex-1", height)
                with (self.net / "codex-1/status.txt").open("a") as status:
                    status.write(f"market-mode {mode}\n")
                text = self.render_headless("Build a calculator.\n\n1. Add subtraction.\n")
                self.assertTrue(text.startswith("## Goals (codex-1 leader)\n"), text)
                self.assertIn("🫘 Add subtraction.", text)

    def age(self, seconds):
        for agent in ("claude-1", "codex-1"):
            path = self.net / agent / "status.txt"
            if path.exists():
                old = path.stat().st_mtime - seconds
                os.utime(path, (old, old))

    def test_a_finished_market_says_done_after_its_nodes_stop(self):
        # A finished market's nodes stop writing status, so the view goes stale.
        for agent in ("claude-1", "codex-1"):
            self.status(agent, 5, finished=True)
        fresh = self.run_functions("market_title")  # observed while the nodes ran
        self.assertEqual(fresh.stdout, "Done")
        self.age(600)
        title = self.run_functions("market_title")
        self.assertEqual(title.returncode, 0, title.stderr)
        self.assertEqual(title.stdout, "Done")
        rendered = self.run_functions("render_plan")
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        self.assertIn("## Done", (self.state / "plan.md").read_text())

    def test_a_stale_unfinished_market_still_says_stale(self):
        for agent in ("claude-1", "codex-1"):
            self.status(agent, 5)
        self.age(600)
        title = self.run_functions("market_title")
        self.assertEqual(title.returncode, 0, title.stderr)
        self.assertEqual(title.stdout, "Market (status stale)")

    def test_conflicting_or_behind_views_cannot_finish_or_roll_back_the_view(self):
        self.status("claude-1", 4)
        self.assertEqual(self.run_functions("render_plan").returncode, 0)
        self.status("claude-1", 5, finished=True)
        self.status("codex-1", 5)
        rendered = self.run_functions("render_plan")
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        self.assertIn("Status observation: conflict", (self.state / "plan.md").read_text())
        self.assertNotEqual(self.run_functions("market_finished").returncode, 0)
        (self.net / "claude-1/status.txt").unlink()
        self.status("codex-1", 3)
        rendered = self.run_functions("render_plan; note_leaders")
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        self.assertIn("last accepted committed height 4", (self.state / "plan.md").read_text())

    def render_headless(self, goal):
        path = self.state / "GOAL.md"
        path.write_text(goal)
        output = self.net / "plan.md"
        result = subprocess.run(["sh", str(source), "render-plan", str(self.net),
                                 "--goal", str(path), "--output", str(output)],
                                text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        return output.read_text()

    def test_headless_plan_omits_status_observation_banner(self):
        for agent in ("claude-1", "codex-1"):
            self.status(agent, 781)
        self.age(600)
        text = self.render_headless("Build a calculator.\n\n1. Add subtraction.\n")
        self.assertTrue(text.startswith("## Goals (status stale)\n"))
        self.assertIn("🫘 Add subtraction.", text)
        self.assertNotIn("Status observation:", text)
        self.assertNotIn("last accepted committed height", text)

    def test_headless_checklist_stays_above_details_with_each_status(self):
        items = ["Add subtraction.", "Add multiplication.", "Add division.", "Add exponentiation."]
        for agent in ("claude-1", "codex-1"):
            self.status(agent, 4)
            with (self.net / agent / "status.txt").open("a") as status:
                status.write("task 1 [closed] calc: Add subtraction.\n"
                             "task 2 [open] calc: Add multiplication.\n"
                             "task 3 [open] calc: Add division.\n"
                             "bid 1 [merged] task 2 by codex-1\n"
                             "bid 2 [pending] task 3 by claude-1\n")
        text = self.render_headless("Build a calculator.\nA wrapped summary.\n\n" +
                                   "\n".join(f"{n}. {item}" for n, item in enumerate(items, 1)) +
                                   "\n\nKeep test.sh unchanged.\n")
        goal = text.split("\n## Contributions\n", 1)[0]
        visible, details = goal.split("<details>", 1)
        self.assertIn("Build a calculator.\nA wrapped summary.", visible)
        for icon, item in zip(("🌳", "🪴", "🌱", "🫘"), items):
            self.assertIn(icon + " " + item, visible)
            self.assertNotIn(item, details)
        self.assertIn("<summary>Details</summary>", details)
        self.assertIn("Keep test.sh unchanged.", details)
        self.assertTrue(details.rstrip().endswith("</details>"))
        self.assertNotIn("the accepted plan", text)
        self.assertIn("<summary>🎫 (claude-1)", text)

    def test_headless_checklist_only_has_no_empty_details(self):
        self.status("claude-1", 4)
        for intro in ("", "Build a calculator.\n\n"):
            with self.subTest(intro=intro):
                text = self.render_headless(intro + "1. Add subtraction.\n2. Add multiplication.\n")
                goal = text.split("\n## Contributions\n", 1)[0]
                self.assertIn("🫘 Add subtraction.", goal)
                self.assertIn("🫘 Add multiplication.", goal)
                self.assertNotIn("<details>", goal)

    def test_headless_rules_between_checklist_items_stay_folded(self):
        self.status("claude-1", 4)
        text = self.render_headless("1. Add subtraction.\n\nKeep test.sh unchanged.\n\n"
                                   "2. Add multiplication.\n\nKeep calc.sh executable.\n")
        visible, details = text.split("\n## Contributions\n", 1)[0].split("<details>", 1)
        self.assertIn("🫘 Add subtraction.", visible)
        self.assertIn("🫘 Add multiplication.", visible)
        self.assertNotIn("Keep", visible)
        self.assertIn("Keep test.sh unchanged.", details)
        self.assertIn("Keep calc.sh executable.", details)

    def test_headless_plan_omits_repository_plan_without_changing_it(self):
        internal_plan = "# Plan\n\n- [ ] Deliver the complete application described in GOAL.md.\n"
        for agent in ("claude-1", "codex-1"):
            self.trees[agent] = self.commit(agent, internal_plan)
            self.status(agent, 4)
            with (self.net / agent / "status.txt").open("a") as status:
                status.write("task 1 [open] calc: Add subtraction.\n"
                             "bid 1 [pending] task 1 by codex-1\n")
        text = self.render_headless("Build a calculator.\n\n1. Add subtraction.\n")
        self.assertEqual(len(re.findall(r"^## Goals(?:\s|$)", text, re.M)), 1)
        self.assertIn("🌱 Add subtraction.", text)
        self.assertIn("## Contributions", text)
        self.assertNotIn("Deliver the complete application", text)
        for agent in ("claude-1", "codex-1"):
            self.assertEqual((self.net / agent / "repos/calc/.plan").read_text(), internal_plan)


if __name__ == "__main__":
    unittest.main()
