"""Every hook command in an agent's frontmatter runs: it calls python3 on a hook file that exists.

A hook file is not executable, so a bare path exits 126, which Claude Code treats as a non-blocking error and the
guarded command runs anyway (found by the template's acceptance run)."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
COMMAND = re.compile(r'^\s*command:\s*(.+?)\s*$', re.M)
FORM = re.compile(r'^python3 "\$CLAUDE_PROJECT_DIR/(?P<path>[^"]+)"$')


class AgentHookCommands(unittest.TestCase):
    def test_every_frontmatter_hook_calls_python3_on_a_real_file(self):
        agents = sorted((ROOT / ".claude/agents").glob("*.md"))
        self.assertTrue(agents, "no agent files found")
        seen = 0
        for agent in agents:
            head = agent.read_text(encoding="utf-8").split("\n---", 1)[0]
            for command in COMMAND.findall(head):
                seen += 1
                with self.subTest(agent=agent.name, command=command):
                    match = FORM.match(command)
                    self.assertIsNotNone(match, f'{agent.name}: write the hook as python3 "$CLAUDE_PROJECT_DIR/<path>"')
                    self.assertTrue((ROOT / match["path"]).is_file(), f"{agent.name}: {match['path']} does not exist")
        self.assertGreater(seen, 0, "no hook commands found in agent frontmatter")


if __name__ == "__main__":
    unittest.main()
