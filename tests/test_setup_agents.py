import argparse
import contextlib
import importlib.util
import io
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "setup-agents.py"
SECRET_DENYLIST_PATHS = (
    ".env*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.keystore",
    "*credentials*",
    "*secret*",
    "id_rsa*",
    "id_ed25519*",
    ".npmrc",
    ".pypirc",
    ".netrc",
    "*.tfstate*",
    "*.tfvars",
)

_SPEC = importlib.util.spec_from_file_location("setup_agents", SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
setup_agents = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = setup_agents
_SPEC.loader.exec_module(setup_agents)


def _write_text(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _make_skill(
    skills_root: Path,
    rel_dir: str,
    name: str,
    description: str = "Test skill.",
    disable_model_invocation: bool = False,
) -> Path:
    skill_dir = skills_root / rel_dir
    extra = "disable-model-invocation: true\n" if disable_model_invocation else ""
    _write_text(
        skill_dir / "SKILL.md",
        f"---\nname: {name}\ndescription: {description}\n{extra}---\nBody\n",
    )
    return skill_dir


class ParserValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _parse(self, filename: str, content: str):
        p = _write_text(self.root / filename, content)
        return setup_agents.parse_agent_source(p)

    def test_empty_inline_permissions_and_eof_frontmatter(self) -> None:
        agent = self._parse(
            "worker.md",
            '---\ndescription: "Worker"\nmode: subagent\npermissions: []\n---',
        )
        self.assertEqual(agent.name, "worker")
        self.assertEqual(agent.mode, "subagent")
        self.assertEqual(agent.permissions, ())
        self.assertEqual(agent.body, "")

    def test_empty_inline_permissions_with_comment(self) -> None:
        agent = self._parse(
            "worker.md",
            '---\ndescription: "Worker"\nmode: primary\npermissions: [] # none\n---\nHello\n',
        )
        self.assertEqual(agent.permissions, ())
        self.assertEqual(agent.body, "Hello")

    def test_valid_block_and_inline_permissions(self) -> None:
        agent = self._parse(
            "worker.md",
            (
                "---\n"
                'description: "Worker"\n'
                "mode: subagent\n"
                "permissions:\n"
                '  - { action: edit, resource: "*", effect: deny }\n'
                "  - action: shell\n"
                '    resource: "*"\n'
                "    effect: ask\n"
                "---\n"
                "Body\n"
            ),
        )
        self.assertEqual(
            agent.permissions,
            (
                setup_agents.Permission(action="edit", resource="*", effect="deny"),
                setup_agents.Permission(action="shell", resource="*", effect="ask"),
            ),
        )

    def test_malformed_block_lines_raise_value_error(self) -> None:
        cases = [
            "  - garbage\n",
            "  -\n",
            '  -{action: edit, resource: "*", effect: deny}\n',
            "  action: edit\n",
            (
                "  - action: edit\n"
                "    action: shell\n"
                '    resource: "*"\n'
                "    effect: deny\n"
            ),
            (
                "  - action: edit\n"
                '    resource: "*"\n'
                "    effect: deny\n"
                "    extra: nope\n"
            ),
            "  - action: edit\n",
        ]
        for idx, perm_block in enumerate(cases):
            with self.subTest(case=idx):
                with self.assertRaises(ValueError):
                    self._parse(
                        f"bad-{idx}.md",
                        f'---\ndescription: "Bad"\nmode: subagent\npermissions:\n{perm_block}---\nBody\n',
                    )

    def test_malformed_inline_permissions_raise_value_error(self) -> None:
        cases = [
            '  - { action: edit, action: shell, resource: "*", effect: deny }\n',
            '  - { action: edit, resource: "unterminated, effect: deny }\n',
            '  - { action: edit, resource: "*" }\n',
            '  - { action: edit, resource: "*", effect: deny, extra: 1 }\n',
            '  - { action: edit, resource: "   ", effect: deny }\n',
            '  - { action: bogustool, resource: "*", effect: deny }\n',
            '  - { action: edit, resource: "*", effect: allow_all }\n',
            "permissions: scalar\n",
        ]
        for idx, perm_line in enumerate(cases):
            with self.subTest(case=idx):
                if perm_line.startswith("permissions:"):
                    body = f'---\ndescription: "Bad"\nmode: subagent\n{perm_line}---\nBody\n'
                else:
                    body = f'---\ndescription: "Bad"\nmode: subagent\npermissions:\n{perm_line}---\nBody\n'
                with self.assertRaises(ValueError):
                    self._parse(f"inline-bad-{idx}.md", body)

    def test_invalid_mode_and_agent_name_traversal(self) -> None:
        with self.assertRaises(ValueError):
            self._parse(
                "badmode.md",
                '---\ndescription: "Bad"\nmode: invalid\npermissions: []\n---\n',
            )
        for bad_name in ("../../.zshrc", "BadName", "a b", "agent;id", "agent\n", "-dash"):
            with self.subTest(bad_name=bad_name):
                with self.assertRaises(ValueError):
                    self._parse(
                        "traversal.md",
                        f'---\nname: "{bad_name}"\ndescription: "Bad"\nmode: subagent\npermissions: []\n---\n',
                    )

    def test_duplicate_agent_names_rejected(self) -> None:
        agents_dir = self.root / "agents"
        _write_text(
            agents_dir / "a.md",
            '---\nname: dup\ndescription: "First"\nmode: subagent\npermissions: []\n---\n',
        )
        _write_text(
            agents_dir / "b.md",
            '---\nname: dup\ndescription: "Second"\nmode: subagent\npermissions: []\n---\n',
        )
        with self.assertRaises(ValueError):
            setup_agents.load_agents(agents_dir)

    def test_models_yaml_rejects_control_characters(self) -> None:
        models_path = _write_text(
            self.root / "models.yaml",
            'agents:\n  antigravity:\n    orchestrator: "google-ai/gemini-4-neon\\nrm -rf /"\n',
        )
        with self.assertRaises(ValueError):
            setup_agents.load_models_yaml(models_path)


class SecurityHardeningTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_render_agy_wrapper_rejects_injection(self) -> None:
        for bad_agent in ("orch;id", "orch$(whoami)", "orch`id`", "a b", "orch\nid"):
            with self.subTest(agent=bad_agent):
                with self.assertRaises(ValueError):
                    setup_agents.render_agy_wrapper(bad_agent, "google-ai/gemini-4-neon#high")

        for bad_model in (
            "google-ai/gemini;id",
            "google-ai/$(id)",
            "google-ai/`id`",
            "google-ai/bad model",
            "google-ai/ok\nrm -rf /",
        ):
            with self.subTest(model=bad_model):
                with self.assertRaises(ValueError):
                    setup_agents.render_agy_wrapper("orchestrator", bad_model)

    def test_render_agy_wrapper_safe_quoting(self) -> None:
        rendered = setup_agents.render_agy_wrapper("orchestrator", "google-ai/gemini-4-neon#high")
        self.assertIn("extra+=(--agent orchestrator)", rendered)
        self.assertIn("extra+=(--model gemini-4-neon-high)", rendered)
        passthrough = setup_agents.render_agy_wrapper("orchestrator", "inherit")
        self.assertIn("extra+=(--agent orchestrator)", passthrough)
        self.assertNotIn("--model ", passthrough)

    def test_installer_write_refuses_dangling_and_live_symlinks(self) -> None:
        target = self.root / "outside.txt"
        target.write_text("KEEP ME", encoding="utf-8")
        live_link = self.root / "live.md"
        live_link.symlink_to(target)

        dangling_target = self.root / "does-not-exist.txt"
        dangling_link = self.root / "dangling.md"
        dangling_link.symlink_to(dangling_target)

        installer = setup_agents.Installer()
        with contextlib.redirect_stdout(io.StringIO()):
            installer.write(live_link, "OVERWRITE")
            installer.write(dangling_link, "CREATE")

        self.assertEqual(installer.conflicts, [live_link, dangling_link])
        self.assertTrue(live_link.is_symlink())
        self.assertTrue(dangling_link.is_symlink())
        self.assertEqual(target.read_text(encoding="utf-8"), "KEEP ME")
        self.assertFalse(dangling_target.exists())

    def test_installer_write_check_and_force_symlink_behavior(self) -> None:
        target = self.root / "target.txt"
        target.write_text("ORIGINAL", encoding="utf-8")
        link = self.root / "agent.md"
        link.symlink_to(target)

        check_inst = setup_agents.Installer(check=True)
        with contextlib.redirect_stdout(io.StringIO()):
            check_inst.write(link, "NEW")
        self.assertEqual(check_inst.conflicts, [link])
        self.assertTrue(link.is_symlink())

        dry_force = setup_agents.Installer(force=True, dry_run=True)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            dry_force.write(link, "NEW")
        self.assertIn("symlink", buf.getvalue())
        self.assertTrue(link.is_symlink())
        self.assertEqual(target.read_text(encoding="utf-8"), "ORIGINAL")

        real_force = setup_agents.Installer(force=True)
        with contextlib.redirect_stdout(io.StringIO()):
            real_force.write(link, "REPLACED")
        self.assertFalse(link.is_symlink())
        self.assertEqual(link.read_text(encoding="utf-8"), "REPLACED")
        self.assertEqual(target.read_text(encoding="utf-8"), "ORIGINAL")

    def test_installer_write_managed_block_refuses_symlink(self) -> None:
        target = self.root / "real_agents.md"
        target.write_text("PRIVATE", encoding="utf-8")
        link = self.root / "AGENTS.md"
        link.symlink_to(target)

        dangling_target = self.root / "missing_agents.md"
        dangling_link = self.root / "DANGLING_AGENTS.md"
        dangling_link.symlink_to(dangling_target)

        inst = setup_agents.Installer()
        with contextlib.redirect_stdout(io.StringIO()):
            inst.write_managed_block(link, "NEW RULES")
            inst.write_managed_block(dangling_link, "NEW RULES")
        self.assertEqual(inst.conflicts, [link, dangling_link])
        self.assertEqual(target.read_text(encoding="utf-8"), "PRIVATE")
        self.assertFalse(dangling_target.exists())
        self.assertTrue(dangling_link.is_symlink())


class PermissionAuditTests(unittest.TestCase):
    def _agent(self, name: str, mode: str, perms):
        return setup_agents.AgentSource(
            name=name,
            description="Test agent",
            mode=mode,
            permissions=tuple(perms),
            body="Body",
            source_path=Path(f"{name}.md"),
        )

    def test_audit_detects_shadowing_clobber_and_harness_gaps(self) -> None:
        P = setup_agents.Permission
        worker = self._agent(
            "worker",
            "subagent",
            [
                P("shell", "*rm -rf*", "deny"),
                P("shell", "*", "allow"),
                P("edit", "~/.gitconfig", "deny"),
                P("skill", "custom", "allow"),
                P("edit", "*", "ask"),
                P("webfetch", "*", "deny"),
            ],
        )
        reader = self._agent(
            "reader",
            "subagent",
            [
                P("edit", "*", "deny"),
                P("shell", "*", "deny"),
            ],
        )
        asker = self._agent(
            "asker",
            "primary",
            [
                P("shell", "*", "ask"),
            ],
        )
        implicit_shell = self._agent(
            "implicit-shell",
            "subagent",
            [
                P("edit", "*", "deny"),
                P("read", "*", "deny"),
                P("skill", "*", "deny"),
            ],
        )
        ask_shadow = self._agent(
            "ask-shadow",
            "subagent",
            [
                P("shell", "*rm -rf*", "deny"),
                P("shell", "*", "ask"),
                P("shell", "*", "deny"),
            ],
        )
        skills_cfg = setup_agents.SkillsConfig(agents={"worker": ("foo",)})

        gaps = setup_agents.audit_permissions(
            [worker, reader, asker, implicit_shell, ask_shadow],
            ["opencode", "claude", "codex", "antigravity"],
            skills_cfg=skills_cfg,
        )
        details = [(g.target, g.agent, g.detail) for g in gaps]

        # Wildcard shadowing (allow and ask)
        self.assertTrue(any(t == "source" and a == "worker" and "shadows" in d for t, a, d in details))
        self.assertTrue(any(t == "source" and a == "ask-shadow" and "wildcard ask" in d and "shadows" in d for t, a, d in details))
        # OpenCode: unverified schema, skill clobber, tilde glob
        self.assertTrue(any(t == "opencode" and a == "worker" and "unverified" in d for t, a, d in details))
        self.assertTrue(any(t == "opencode" and a == "worker" and "skill" in d for t, a, d in details))
        self.assertTrue(any(t == "opencode" and a == "worker" and "~/" in d for t, a, d in details))
        # Claude: scoped drop, non-shell ask, shell: * -> ask (no false positive when overridden by deny), read/skill wildcard deny
        self.assertTrue(any(t == "claude" and a == "worker" and "scoped rule" in d for t, a, d in details))
        self.assertTrue(any(t == "claude" and a == "worker" and "non-shell ask" in d for t, a, d in details))
        self.assertTrue(any(t == "claude" and a == "asker" and "permissionMode: default" in d for t, a, d in details))
        self.assertFalse(any(t == "claude" and a == "ask-shadow" and "permissionMode: default" in d for t, a, d in details))
        self.assertTrue(any(t == "claude" and a == "implicit-shell" and "wildcard read" in d for t, a, d in details))
        self.assertTrue(any(t == "claude" and a == "implicit-shell" and "wildcard skill" in d for t, a, d in details))
        # Codex: edit:*->deny allowed, other rules dropped
        self.assertFalse(any(t == "codex" and a == "reader" and "edit" in d and "deny" in d for t, a, d in details))
        self.assertTrue(any(t == "codex" and a == "reader" and "shell" in d for t, a, d in details))
        # Antigravity: scoped drop, shell ask->sandbox, absent shell->auto, single web deny, read/skill deny, non-shell ask
        self.assertTrue(any(t == "antigravity" and a == "worker" and "scoped rule" in d for t, a, d in details))
        self.assertTrue(any(t == "antigravity" and a == "worker" and "non-shell ask" in d and "edit: * -> ask" in d for t, a, d in details))
        self.assertTrue(any(t == "antigravity" and a == "asker" and '"sandbox"' in d for t, a, d in details))
        self.assertTrue(any(t == "antigravity" and a == "implicit-shell" and '"auto"' in d for t, a, d in details))
        self.assertTrue(any(t == "antigravity" and a == "implicit-shell" and "wildcard read" in d for t, a, d in details))
        self.assertTrue(any(t == "antigravity" and a == "implicit-shell" and "wildcard skill" in d for t, a, d in details))
        self.assertTrue(any(t == "antigravity" and a == "worker" and "search_web" in d for t, a, d in details))
        self.assertFalse(any(t == "antigravity" and a == "reader" for t, a, _ in details))

    def test_real_agent_sources_antigravity_zero_gaps_for_explorer_and_advisor(self) -> None:
        agents = setup_agents.load_agents(REPO_ROOT / "agent-sources")
        gaps = setup_agents.audit_permissions(agents, ["antigravity"])
        self.assertFalse(any(g.agent in ("explorer", "advisor") for g in gaps))

    def test_run_sync_antigravity_strict_permissions_allows_shell_denied_readers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            agent_dir = root / "agents"
            rule_dir = root / "rules"
            skill_dir = root / "skills"
            models_path = _write_text(
                root / "models.yaml",
                (
                    "agents:\n"
                    "  antigravity:\n"
                    "    explorer: google-ai/gemini-4-neon#medium\n"
                    "    advisor: google-ai/gemini-4-neon#high\n"
                ),
            )
            skills_cfg_path = _write_text(root / "skills.yaml", "default_enabled: false\n")
            _write_text(
                agent_dir / "explorer.md",
                (
                    "---\n"
                    'description: "Explorer"\n'
                    "mode: subagent\n"
                    "permissions:\n"
                    '  - { action: edit, resource: "*", effect: deny }\n'
                    '  - { action: shell, resource: "*", effect: deny }\n'
                    '  - { action: subagent, resource: "*", effect: deny }\n'
                    "---\nBody\n"
                ),
            )
            _write_text(
                agent_dir / "advisor.md",
                (
                    "---\n"
                    'description: "Advisor"\n'
                    "mode: subagent\n"
                    "permissions:\n"
                    '  - { action: edit, resource: "*", effect: deny }\n'
                    '  - { action: shell, resource: "*", effect: deny }\n'
                    '  - { action: subagent, resource: "*", effect: deny }\n'
                    '  - { action: webfetch, resource: "*", effect: deny }\n'
                    '  - { action: websearch, resource: "*", effect: deny }\n'
                    "---\nBody\n"
                ),
            )
            rule_dir.mkdir()
            skill_dir.mkdir()

            stderr = io.StringIO()
            with mock.patch.object(setup_agents, "AGENT_SOURCES_DIR", agent_dir), \
                 mock.patch.object(setup_agents, "RULE_SOURCES_DIR", rule_dir), \
                 mock.patch.object(setup_agents, "SKILL_SOURCES_DIR", skill_dir), \
                 contextlib.redirect_stderr(stderr), \
                 contextlib.redirect_stdout(io.StringIO()):
                rc = setup_agents.main(
                    [
                        "--home", str(home),
                        "--targets", "antigravity",
                        "--models", str(models_path),
                        "--skills-config", str(skills_cfg_path),
                        "--strict-permissions",
                    ]
                )
            self.assertEqual(rc, 0, stderr.getvalue())
            self.assertNotIn("[perm-gap]", stderr.getvalue())

    def test_wildcard_before_scoped_not_flagged_as_shadowing(self) -> None:
        P = setup_agents.Permission
        agent = self._agent(
            "safe",
            "subagent",
            [P("shell", "*", "allow"), P("shell", "*rm -rf*", "deny")],
        )
        gaps = setup_agents.audit_permissions([agent], ["opencode"])
        self.assertFalse(any(g.target == "source" for g in gaps))

    def test_run_sync_strict_no_agents_and_target_scoping(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            agent_dir = root / "agents"
            rule_dir = root / "rules"
            skill_dir = root / "skills"
            models_path = _write_text(
                root / "models.yaml",
                "agents:\n  claude:\n    worker: sonnet#high\n",
            )
            skills_cfg_path = _write_text(root / "skills.yaml", "default_enabled: false\n")
            _write_text(
                agent_dir / "worker.md",
                (
                    "---\n"
                    'description: "Worker"\n'
                    "mode: subagent\n"
                    "permissions:\n"
                    '  - { action: shell, resource: "*git push*", effect: deny }\n'
                    "---\nBody\n"
                ),
            )
            rule_dir.mkdir()
            skill_dir.mkdir()

            with mock.patch.object(setup_agents, "AGENT_SOURCES_DIR", agent_dir), \
                 mock.patch.object(setup_agents, "RULE_SOURCES_DIR", rule_dir), \
                 mock.patch.object(setup_agents, "SKILL_SOURCES_DIR", skill_dir):
                # --strict-permissions aborts before writing any files
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(io.StringIO()):
                    rc = setup_agents.main(
                        [
                            "--home", str(home),
                            "--targets", "claude",
                            "--models", str(models_path),
                            "--skills-config", str(skills_cfg_path),
                            "--strict-permissions",
                        ]
                    )
                self.assertEqual(rc, 1)
                self.assertFalse(home.exists())
                self.assertIn("[perm-gap] claude/worker:", stderr.getvalue())

                # Default run prints concise summary line
                stderr_sum = io.StringIO()
                with contextlib.redirect_stderr(stderr_sum), contextlib.redirect_stdout(io.StringIO()):
                    rc = setup_agents.main(
                        [
                            "--home", str(home),
                            "--targets", "claude",
                            "--models", str(models_path),
                            "--skills-config", str(skills_cfg_path),
                            "--dry-run",
                        ]
                    )
                self.assertEqual(rc, 0)
                self.assertIn("1 gap(s) (pass --audit-permissions for details)", stderr_sum.getvalue())

                # --audit-permissions prints individual gap lines
                stderr_det = io.StringIO()
                with contextlib.redirect_stderr(stderr_det), contextlib.redirect_stdout(io.StringIO()):
                    rc = setup_agents.main(
                        [
                            "--home", str(home),
                            "--targets", "claude",
                            "--models", str(models_path),
                            "--skills-config", str(skills_cfg_path),
                            "--dry-run",
                            "--audit-permissions",
                        ]
                    )
                self.assertEqual(rc, 0)
                self.assertIn("scoped rule dropped by render_claude_agent", stderr_det.getvalue())
                self.assertNotIn("antigravity/worker", stderr_det.getvalue())

                # --no-agents skips audit even with --strict-permissions
                stderr_skip = io.StringIO()
                with contextlib.redirect_stderr(stderr_skip), contextlib.redirect_stdout(io.StringIO()):
                    rc = setup_agents.main(
                        [
                            "--home", str(home),
                            "--targets", "claude",
                            "--models", str(models_path),
                            "--skills-config", str(skills_cfg_path),
                            "--no-agents",
                            "--no-skills",
                            "--strict-permissions",
                        ]
                    )
                self.assertEqual(rc, 0)
                self.assertNotIn("[perm-gap]", stderr_skip.getvalue())

    def test_upfront_agy_wrapper_failure_writes_zero_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            agent_dir = root / "agents"
            rule_dir = root / "rules"
            skill_dir = root / "skills"
            models_path = _write_text(
                root / "models.yaml",
                (
                    "agents:\n"
                    "  claude:\n"
                    "    orch: opus#high\n"
                    "  antigravity:\n"
                    '    orch: "google-ai/bad;id"\n'
                ),
            )
            skills_cfg_path = _write_text(root / "skills.yaml", "default_enabled: false\n")
            _write_text(
                agent_dir / "orch.md",
                '---\ndescription: "Orchestrator"\nmode: primary\npermissions: []\n---\nBody\n',
            )
            rule_dir.mkdir()
            skill_dir.mkdir()

            stderr = io.StringIO()
            with mock.patch.object(setup_agents, "AGENT_SOURCES_DIR", agent_dir), \
                 mock.patch.object(setup_agents, "RULE_SOURCES_DIR", rule_dir), \
                 mock.patch.object(setup_agents, "SKILL_SOURCES_DIR", skill_dir), \
                 contextlib.redirect_stderr(stderr), \
                 contextlib.redirect_stdout(io.StringIO()):
                rc = setup_agents.main(
                    [
                        "--home", str(home),
                        "--targets", "claude,antigravity",
                        "--models", str(models_path),
                        "--skills-config", str(skills_cfg_path),
                    ]
                )
            self.assertEqual(rc, 1)
            self.assertIn("Invalid cli model slug", stderr.getvalue())
            self.assertFalse(home.exists())


class SkillsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_opencode_primary_allowlist_and_isolation(self) -> None:
        skills_root = self.root / "skills"
        _make_skill(skills_root, "slash-helper", "slash-helper")
        _make_skill(skills_root, "pack/orig-helper", "orig-helper")
        _make_skill(skills_root, "pack/claude-only", "claude-only")
        _make_skill(skills_root, "pack/default-only", "default-only")
        _make_skill(skills_root, "pack/bound", "bound")

        cfg = setup_agents.SkillsConfig(
            default_enabled=True,
            agents={
                "orch": ("bound",),
                "sub": ("bound",),
            },
            skills={
                "slash-helper": setup_agents.SkillOverride(enabled=True),
                "pack/orig-helper": setup_agents.SkillOverride(enabled=True, name="renamed-helper"),
                "pack/claude-only": setup_agents.SkillOverride(enabled=True, targets=("claude",)),
            },
        )
        resolved = setup_agents.load_skills(skills_root, cfg)

        # resolve_agent_skills_for_harness must NOT leak slash-helper to any harness
        for harness in ("claude", "codex", "antigravity", "opencode"):
            self.assertEqual(
                setup_agents.resolve_agent_skills_for_harness("orch", harness, cfg, resolved),
                ("bound",),
            )

        agents = [
            setup_agents.AgentSource("orch", "Primary", "primary", (), "Body", Path("orch.md")),
            setup_agents.AgentSource("free", "Unbound", "primary", (), "Body", Path("free.md")),
            setup_agents.AgentSource("sub", "Sub", "subagent", (), "Body", Path("sub.md")),
        ]
        models_cfg = {
            "opencode": {"orch": "m1", "free": "m1", "sub": "m1"},
        }
        home = self.root / "home"
        inst = setup_agents.Installer()
        with contextlib.redirect_stdout(io.StringIO()):
            setup_agents.install_opencode(
                home=home,
                agents=agents,
                rules=[],
                models_cfg=models_cfg,
                models_path=self.root / "models.yaml",
                installer=inst,
                do_agents=True,
                do_rules=False,
                prune=False,
                agy_model_mode="tier",
                skills_cfg=cfg,
                resolved_skills=resolved,
            )

        orch_text = (home / ".config" / "opencode" / "agents" / "orch.md").read_text(encoding="utf-8")
        free_text = (home / ".config" / "opencode" / "agents" / "free.md").read_text(encoding="utf-8")
        sub_text = (home / ".config" / "opencode" / "agents" / "sub.md").read_text(encoding="utf-8")

        self.assertIn('resource: "bound", effect: allow', orch_text)
        self.assertIn('resource: "slash-helper", effect: allow', orch_text)
        self.assertIn('resource: "renamed-helper", effect: allow', orch_text)
        self.assertNotIn("claude-only", orch_text)
        self.assertNotIn("default-only", orch_text)

        self.assertNotIn("action: skill", free_text)
        self.assertIn('resource: "bound", effect: allow', sub_text)
        self.assertNotIn("slash-helper", sub_text)
        self.assertNotIn("renamed-helper", sub_text)

    def test_unknown_key_conflict_and_case_collision_in_both_loaders(self) -> None:
        # Unknown key in skills:
        empty_skills = self.root / "empty-skills"
        empty_skills.mkdir()
        unknown_cfg = setup_agents.SkillsConfig(
            skills={"missing-skill": setup_agents.SkillOverride(enabled=True)}
        )
        with self.assertRaises(ValueError):
            setup_agents.load_skills(empty_skills, unknown_cfg)
        with self.assertRaises(ValueError):
            setup_agents.discover_skill_catalog(empty_skills, unknown_cfg)

        # Both rel_source and name override for same nested skill
        nested_skills = self.root / "nested-skills"
        _make_skill(nested_skills, "group/my-skill", "my-skill")
        conflict_cfg = setup_agents.SkillsConfig(
            skills={
                "group/my-skill": setup_agents.SkillOverride(enabled=True),
                "my-skill": setup_agents.SkillOverride(enabled=False),
            }
        )
        with self.assertRaises(ValueError):
            setup_agents.load_skills(nested_skills, conflict_cfg)
        with self.assertRaises(ValueError):
            setup_agents.discover_skill_catalog(nested_skills, conflict_cfg)

        # Top-level skill where rel_source == name must not falsely conflict
        top_skills = self.root / "top-skills"
        _make_skill(top_skills, "solo", "solo")
        top_cfg = setup_agents.SkillsConfig(
            skills={"solo": setup_agents.SkillOverride(enabled=True)}
        )
        self.assertEqual(len(setup_agents.load_skills(top_skills, top_cfg)), 1)
        self.assertEqual(len(setup_agents.discover_skill_catalog(top_skills, top_cfg)), 1)

        # Case-insensitive bucket collision
        collision_skills = self.root / "collision-skills"
        _make_skill(collision_skills, "a/alpha", "Alpha")
        _make_skill(collision_skills, "b/alpha", "alpha")
        collision_cfg = setup_agents.SkillsConfig(default_enabled=True)
        with self.assertRaises(ValueError):
            setup_agents.load_skills(collision_skills, collision_cfg)
        with self.assertRaises(ValueError):
            setup_agents.discover_skill_catalog(collision_skills, collision_cfg)

        # Same name in disjoint buckets is allowed
        disjoint_cfg = setup_agents.SkillsConfig(
            default_enabled=True,
            skills={
                "a/alpha": setup_agents.SkillOverride(targets=("claude",)),
                "b/alpha": setup_agents.SkillOverride(targets=("shared",)),
            },
        )
        self.assertEqual(len(setup_agents.load_skills(collision_skills, disjoint_cfg)), 2)

    def test_slash_only_bound_warning_and_claude_over_5_warning(self) -> None:
        skills_root = self.root / "skills"
        for i in range(6):
            _make_skill(skills_root, f"s{i}", f"s{i}", disable_model_invocation=(i == 0))
        cfg = setup_agents.SkillsConfig(
            default_enabled=False,
            agents={"worker": tuple(f"s{i}" for i in range(6))},
        )
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            setup_agents.load_skills(skills_root, cfg)
        self.assertIn("slash-only skill 's0'", stderr.getvalue())

        agent_dir = self.root / "agents"
        _write_text(
            agent_dir / "worker.md",
            '---\ndescription: "W"\nmode: subagent\npermissions: []\n---\nBody\n',
        )
        rule_dir = self.root / "rules"
        rule_dir.mkdir()
        models_path = _write_text(
            self.root / "models.yaml",
            "agents:\n  claude:\n    worker: sonnet#high\n",
        )
        skills_cfg_path = _write_text(
            self.root / "skills.yaml",
            "default_enabled: false\nagents:\n  worker: [s0, s1, s2, s3, s4, s5]\n",
        )
        stderr_sync = io.StringIO()
        with mock.patch.object(setup_agents, "AGENT_SOURCES_DIR", agent_dir), \
             mock.patch.object(setup_agents, "RULE_SOURCES_DIR", rule_dir), \
             mock.patch.object(setup_agents, "SKILL_SOURCES_DIR", skills_root), \
             contextlib.redirect_stderr(stderr_sync), \
             contextlib.redirect_stdout(io.StringIO()):
            rc = setup_agents.main(
                [
                    "--home", str(self.root / "home"),
                    "--targets", "claude",
                    "--models", str(models_path),
                    "--skills-config", str(skills_cfg_path),
                    "--dry-run",
                ]
            )
        self.assertEqual(rc, 0)
        self.assertIn("claude/worker has 6 preloaded skills (>5 recommended)", stderr_sync.getvalue())

    def test_inspect_installed_skill_dir_skips_ds_store(self) -> None:
        dest = self.root / "installed-skill"
        _write_text(dest / "SKILL.md", "---\nname: demo\n---\n")
        _write_text(dest / ".DS_Store", "junk")
        _write_text(dest / "__pycache__" / "x.pyc", "junk")
        _write_text(dest / ".git" / "HEAD", "ref: refs/heads/main\n")
        _write_text(dest / setup_agents.SKILL_MARKER_FILE, "{}\n")

        actual_files, actual_symlinks, actual_dirs = setup_agents._inspect_installed_skill_dir(dest)
        self.assertIn("SKILL.md", actual_files)
        self.assertIn(setup_agents.SKILL_MARKER_FILE, actual_files)
        self.assertNotIn(".DS_Store", actual_files)
        self.assertEqual(actual_symlinks, [])
        self.assertEqual(actual_dirs, [])

    def test_run_sync_rejects_unknown_agent(self) -> None:
        agent_dir = self.root / "agents"
        _write_text(
            agent_dir / "real.md",
            '---\ndescription: "R"\nmode: primary\npermissions: []\n---\nBody\n',
        )
        rules_dir = self.root / "rules"
        rules_dir.mkdir()
        skills_root = self.root / "skills"
        _make_skill(skills_root, "demo", "demo")
        models_path = _write_text(self.root / "models.yaml", "agents:\n  opencode:\n    real: m1\n")
        skills_cfg_path = _write_text(
            self.root / "skills.yaml",
            "default_enabled: false\nagents:\n  ghost: [demo]\n",
        )
        args = argparse.Namespace(
            models=models_path,
            skills_config=skills_cfg_path,
            profile=None,
            skills_index_file=None,
            agy_model_mode="tier",
            home=self.root / "home",
            dry_run=True,
            check=False,
            diff=False,
            force=False,
            prune=False,
            prune_unmanaged=False,
            no_agents=False,
            no_rules=False,
            no_skills=False,
            audit_permissions=False,
            strict_permissions=False,
        )
        with mock.patch.object(setup_agents, "AGENT_SOURCES_DIR", agent_dir), \
             mock.patch.object(setup_agents, "RULE_SOURCES_DIR", rules_dir), \
             mock.patch.object(setup_agents, "SKILL_SOURCES_DIR", skills_root):
            with self.assertRaises(ValueError):
                setup_agents.run_sync(args, setup_agents.ALL_TARGETS)


class AntigravityLocalDiscoveryTests(unittest.TestCase):
    def _agent(self, name: str, mode: str, perms, body: str = "Body"):
        return setup_agents.AgentSource(
            name=name,
            description="Test agent",
            mode=mode,
            permissions=tuple(perms),
            body=body,
            source_path=Path(f"{name}.md"),
        )

    def test_render_agy_agent_local_discovery_predicate_matrix(self) -> None:
        P = setup_agents.Permission
        primary_ask = self._agent("orchestrator", "primary", [P("shell", "*", "ask")])

        # Primary with shell ask + subagent allowed + unsorted/duplicate/empty list
        rendered = setup_agents.render_agy_agent(
            primary_ask,
            "google-ai/gemini-4-neon#high",
            shell_denied_subagents=["explorer", "advisor", "explorer", ""],
        )
        self.assertIn("## Antigravity local discovery", rendered)
        self.assertIn("`advisor`, `explorer`", rendered)
        self.assertNotIn("## Antigravity local file access", rendered)
        self.assertNotIn("rg -n", rendered)
        self.assertIn(" -- ", rendered)
        self.assertIn(".env*", rendered)
        self.assertIn("--glob '!.env*'", rendered)
        self.assertIn("--exclude='.env*'", rendered)

        # Primary with empty or None shell_denied_subagents omits local discovery
        for empty_arg in ([], None):
            with self.subTest(shell_denied_subagents=empty_arg):
                out = setup_agents.render_agy_agent(
                    primary_ask,
                    "google-ai/gemini-4-neon#high",
                    shell_denied_subagents=empty_arg,
                )
                self.assertNotIn("## Antigravity local discovery", out)
                self.assertNotIn("## Antigravity local file access", out)

        # Primary with shell denied omits both notes
        primary_no_shell = self._agent("orchestrator", "primary", [P("shell", "*", "deny")])
        out_no_shell = setup_agents.render_agy_agent(
            primary_no_shell,
            "google-ai/gemini-4-neon#high",
            shell_denied_subagents=["explorer"],
        )
        self.assertNotIn("## Antigravity local discovery", out_no_shell)
        self.assertNotIn("## Antigravity local file access", out_no_shell)

        # Primary with subagent denied omits local discovery
        primary_no_sub = self._agent(
            "orchestrator",
            "primary",
            [P("shell", "*", "ask"), P("subagent", "*", "deny")],
        )
        out_no_sub = setup_agents.render_agy_agent(
            primary_no_sub,
            "google-ai/gemini-4-neon#high",
            shell_denied_subagents=["explorer"],
        )
        self.assertNotIn("## Antigravity local discovery", out_no_sub)
        self.assertNotIn("## Antigravity local file access", out_no_sub)

        # Shell-denied subagents (explorer-like, advisor-like, edit-allowed editor-no-shell)
        sub_cases = [
            self._agent(
                "explorer",
                "subagent",
                [P("edit", "*", "deny"), P("shell", "*", "deny"), P("subagent", "*", "deny")],
            ),
            self._agent(
                "advisor",
                "subagent",
                [
                    P("edit", "*", "deny"),
                    P("shell", "*", "deny"),
                    P("subagent", "*", "deny"),
                    P("webfetch", "*", "deny"),
                    P("websearch", "*", "deny"),
                ],
            ),
            self._agent(
                "editor-no-shell",
                "subagent",
                [P("shell", "*", "deny"), P("subagent", "*", "deny")],
            ),
        ]
        for sub in sub_cases:
            with self.subTest(subagent=sub.name):
                out_sub = setup_agents.render_agy_agent(
                    sub,
                    "google-ai/gemini-4-neon#medium",
                    shell_denied_subagents=["explorer", "advisor"],
                )
                self.assertIn("## Antigravity local file access", out_sub)
                self.assertNotIn("## Antigravity local discovery", out_sub)
                self.assertIn('commandExecutionPolicy: "off"', out_sub)
                self.assertNotIn("  - run_command", out_sub)
                self.assertNotIn("  - manage_task", out_sub)
                if sub.name == "editor-no-shell":
                    self.assertIn("  - write_file", out_sub)
                    self.assertIn("  - edit_file", out_sub)

        # Shell-capable subagent omits both notes
        impl = self._agent("implementer-complex", "subagent", [P("shell", "*", "ask")])
        out_impl = setup_agents.render_agy_agent(
            impl,
            "google-ai/gemini-4-neon#high",
            shell_denied_subagents=["explorer", "advisor"],
        )
        self.assertNotIn("## Antigravity local discovery", out_impl)
        self.assertNotIn("## Antigravity local file access", out_impl)

    def test_render_agy_agent_empty_and_whitespace_body_no_leading_blank_line(self) -> None:
        P = setup_agents.Permission
        for body in ("", "   \n"):
            with self.subTest(body=body):
                sub = self._agent("explorer", "subagent", [P("shell", "*", "deny")], body=body)
                out_sub = setup_agents.render_agy_agent(sub, "google-ai/gemini-4-neon#medium")
                self.assertNotIn("---\n\n", out_sub)
                self.assertIn("---\n## Antigravity local file access\n", out_sub)

                primary = self._agent("orchestrator", "primary", [P("shell", "*", "ask")], body=body)
                out_primary = setup_agents.render_agy_agent(
                    primary,
                    "google-ai/gemini-4-neon#high",
                    subagent_models=[("explorer", "gemini-4-neon-medium")],
                    shell_denied_subagents=["explorer"],
                )
                self.assertNotIn("---\n\n", out_primary)
                self.assertIn("---\n## Antigravity subagent models\n", out_primary)
                self.assertIn("\n\n## Antigravity local discovery\n", out_primary)

    def test_install_antigravity_wires_shell_denied_subagents(self) -> None:
        P = setup_agents.Permission
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            models_cfg = {
                "antigravity": {
                    "orchestrator": "google-ai/gemini-4-neon#high",
                    "explorer": "google-ai/gemini-4-neon#medium",
                    "advisor": "google-ai/gemini-4-neon#high",
                    "implementer-complex": "google-ai/gemini-4-neon#high",
                }
            }
            agents = [
                self._agent("orchestrator", "primary", [P("shell", "*", "ask")]),
                self._agent("explorer", "subagent", [P("edit", "*", "deny"), P("shell", "*", "deny")]),
                self._agent("advisor", "subagent", [P("edit", "*", "deny"), P("shell", "*", "deny")]),
                self._agent("implementer-complex", "subagent", [P("shell", "*", "ask")]),
            ]
            inst = setup_agents.Installer()
            with contextlib.redirect_stdout(io.StringIO()):
                setup_agents.install_antigravity(
                    home=home,
                    agents=agents,
                    rules=[],
                    models_cfg=models_cfg,
                    models_path=home / "models.yaml",
                    installer=inst,
                    do_agents=True,
                    do_rules=False,
                    prune=False,
                    agy_model_mode="tier",
                )
            agents_dir = home / ".gemini" / "config" / "agents"
            orch_text = (agents_dir / "orchestrator.md").read_text(encoding="utf-8")
            models_pos = orch_text.find("## Antigravity subagent models")
            disc_pos = orch_text.find("## Antigravity local discovery")
            self.assertNotEqual(models_pos, -1)
            self.assertNotEqual(disc_pos, -1)
            self.assertLess(models_pos, disc_pos)
            self.assertIn("`advisor`, `explorer`", orch_text)

            for name in ("explorer", "advisor"):
                sub_text = (agents_dir / f"{name}.md").read_text(encoding="utf-8")
                self.assertIn("## Antigravity local file access", sub_text)
                self.assertNotIn("run_command", sub_text)

            impl_text = (agents_dir / "implementer-complex.md").read_text(encoding="utf-8")
            self.assertNotIn("## Antigravity local discovery", impl_text)
            self.assertNotIn("## Antigravity local file access", impl_text)

            # With zero shell-denied subagents, orchestrator omits local discovery
            home_none = home / "none"
            inst_none = setup_agents.Installer()
            agents_none = [
                self._agent("orchestrator", "primary", [P("shell", "*", "ask")]),
                self._agent("implementer-complex", "subagent", [P("shell", "*", "ask")]),
            ]
            with contextlib.redirect_stdout(io.StringIO()):
                setup_agents.install_antigravity(
                    home=home_none,
                    agents=agents_none,
                    rules=[],
                    models_cfg=models_cfg,
                    models_path=home_none / "models.yaml",
                    installer=inst_none,
                    do_agents=True,
                    do_rules=False,
                    prune=False,
                    agy_model_mode="tier",
                )
            orch_none_text = (
                home_none / ".gemini" / "config" / "agents" / "orchestrator.md"
            ).read_text(encoding="utf-8")
            self.assertNotIn("## Antigravity local discovery", orch_none_text)

    def test_non_antigravity_renderers_omit_local_discovery_notes(self) -> None:
        P = setup_agents.Permission
        primary = self._agent("orchestrator", "primary", [P("shell", "*", "ask")])
        sub = self._agent("explorer", "subagent", [P("edit", "*", "deny"), P("shell", "*", "deny")])
        renderers = [
            (setup_agents.render_opencode_agent, "anthropic/claude-sonnet-4#high"),
            (setup_agents.render_claude_agent, "sonnet#high"),
            (setup_agents.render_codex_agent, "openai/gpt-5#high"),
        ]
        for renderer, spec in renderers:
            for agent in (primary, sub):
                with self.subTest(renderer=renderer.__name__, agent=agent.name):
                    out = renderer(agent, spec)
                    self.assertNotIn("## Antigravity local discovery", out)
                    self.assertNotIn("## Antigravity local file access", out)


class CliSmokeTests(unittest.TestCase):
    def test_dry_run_sync_check_and_strict_flags(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            dry = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "--home", str(home), "--dry-run"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(dry.returncode, 0, dry.stderr)
            self.assertEqual(list(home.iterdir()), [])

            strict = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "--home", str(home), "--strict-permissions"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(strict.returncode, 1, strict.stderr)
            self.assertEqual(list(home.iterdir()), [])
            self.assertIn("[perm-gap]", strict.stderr)

            removed_flag = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_PATH),
                    "--home", str(home),
                    "--skills-index",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(removed_flag.returncode, 2)

            sync = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "--home", str(home)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(sync.returncode, 0, sync.stderr)
            self.assertTrue((home / ".config" / "opencode" / "agents").is_dir())
            self.assertTrue((home / ".claude" / "agents").is_dir())
            self.assertTrue((home / ".codex" / "agents").is_dir())
            self.assertTrue((home / ".gemini" / "config" / "agents").is_dir())
            agy_agents_dir = home / ".gemini" / "config" / "agents"
            orch_text = (agy_agents_dir / "orchestrator.md").read_text(encoding="utf-8")
            self.assertIn("## Antigravity local discovery", orch_text)
            self.assertIn("`advisor`, `explorer`", orch_text)
            self.assertIn("<!-- rule: orchestrator-workflow -->", orch_text)
            self.assertIn("<!-- rule: commit-and-pr-gate -->", orch_text)
            self.assertIn("<!-- rule: i-have-adhd -->", orch_text)
            self.assertNotIn("\n## Local runtime concurrency\n", orch_text)
            for reader_name in ("explorer", "advisor"):
                reader_text = (agy_agents_dir / f"{reader_name}.md").read_text(encoding="utf-8")
                self.assertIn("## Antigravity local file access", reader_text)
                self.assertNotIn("  - run_command", reader_text)
            self.assertNotIn("<!-- rule:", (agy_agents_dir / "explorer.md").read_text(encoding="utf-8"))
            impl_simple_text = (agy_agents_dir / "implementer-simple.md").read_text(encoding="utf-8")
            self.assertIn("<!-- rule: git-and-exemptions -->", impl_simple_text)
            for absent_rule in (
                "orchestrator-workflow",
                "commit-and-pr-gate",
                "agent-routing",
                "caveman",
                "i-have-adhd",
            ):
                self.assertNotIn(f"<!-- rule: {absent_rule} -->", impl_simple_text)

            opencode_orch = (home / ".config" / "opencode" / "agents" / "orchestrator.md").read_text(
                encoding="utf-8"
            )
            claude_orch = (home / ".claude" / "agents" / "orchestrator.md").read_text(
                encoding="utf-8"
            )
            codex_orch = (home / ".codex" / "agents" / "orchestrator.toml").read_text(
                encoding="utf-8"
            )
            self.assertIn("\n## Local runtime concurrency\n", opencode_orch)
            self.assertNotIn("\n## Local runtime concurrency\n", claude_orch)
            self.assertNotIn("\n## Local runtime concurrency\n", codex_orch)
            self.assertIn("\n## Local strict search-and-replace\n", opencode_orch)
            self.assertNotIn("\n## Local strict search-and-replace\n", claude_orch)
            self.assertNotIn("\n## Local strict search-and-replace\n", codex_orch)
            self.assertNotIn("\n## Local strict search-and-replace\n", orch_text)
            opencode_simple = (home / ".config" / "opencode" / "agents" / "implementer-simple.md").read_text(
                encoding="utf-8"
            )
            claude_simple = (home / ".claude" / "agents" / "implementer-simple.md").read_text(
                encoding="utf-8"
            )
            codex_simple = (home / ".codex" / "agents" / "implementer-simple.toml").read_text(
                encoding="utf-8"
            )
            self.assertIn("\n## Local strict search-and-replace\n", opencode_simple)
            self.assertNotIn("\n## Local strict search-and-replace\n", claude_simple)
            self.assertNotIn("\n## Local strict search-and-replace\n", codex_simple)
            self.assertNotIn("\n## Local strict search-and-replace\n", impl_simple_text)
            for non_strict in ("explorer", "advisor", "implementer-complex"):
                text = (home / ".config" / "opencode" / "agents" / f"{non_strict}.md").read_text(
                    encoding="utf-8"
                )
                self.assertNotIn("\n## Local strict search-and-replace\n", text)
            self.assertNotIn("<!-- rule:", claude_orch)

            agy_rules = sorted(p.name for p in (home / ".gemini" / "config" / "rules").glob("*.md"))
            self.assertEqual(agy_rules, ["shared-guardrails.md"])
            claude_rules = sorted(p.name for p in (home / ".claude" / "rules").glob("*.md"))
            self.assertEqual(len(claude_rules), 9)
            for expected_rule in (
                "shared-guardrails.md",
                "git-and-exemptions.md",
                "orchestrator-workflow.md",
                "commit-and-pr-gate.md",
            ):
                self.assertIn(expected_rule, claude_rules)
            self.assertNotIn("agent-routing.md", claude_rules)

            self.assertTrue((home / "agy-default.zsh").is_file())
            self.assertTrue((home / "SKILLS-INDEX.md").is_file())

            check = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "--home", str(home), "--check"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(check.returncode, 0, check.stderr + check.stdout)


class RuleScopingAndLimitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _agent(self, name: str, mode: str) -> setup_agents.AgentSource:
        return setup_agents.AgentSource(
            name=name,
            description=f"{name} description",
            mode=mode,
            permissions=(),
            body="Base body.",
            source_path=self.root / f"{name}.md",
        )

    def test_parse_rule_source_valid_cases(self) -> None:
        global_rule = setup_agents.parse_rule_source(
            _write_text(self.root / "global.md", "# Global\nBody text.\n")
        )
        self.assertEqual(global_rule.name, "global")
        self.assertIsNone(global_rule.agents)
        self.assertEqual(global_rule.content, "# Global\nBody text.")

        thematic_rule = setup_agents.parse_rule_source(
            _write_text(self.root / "break.md", "----\nBody\n")
        )
        self.assertIsNone(thematic_rule.agents)
        self.assertEqual(thematic_rule.content, "----\nBody")

        inline_rule = setup_agents.parse_rule_source(
            _write_text(
                self.root / "inline.md",
                "---\nagents: [orchestrator, advisor]\n---\nScoped body.\n",
            )
        )
        self.assertEqual(inline_rule.agents, ("orchestrator", "advisor"))
        self.assertEqual(inline_rule.content, "Scoped body.")

        block_rule = setup_agents.parse_rule_source(
            _write_text(
                self.root / "block.md",
                "---\nagents:\n  - orchestrator\n  - advisor\n---\nBlock body.\n",
            )
        )
        self.assertEqual(block_rule.agents, ("orchestrator", "advisor"))
        self.assertEqual(block_rule.content, "Block body.")

    def test_parse_rule_source_adversarial_cases(self) -> None:
        cases = {
            "bom": "\ufeff---\nagents: [orchestrator]\n---\nBody\n",
            "unterminated": "---\nagents: [orchestrator]\nBody\n",
            "empty_frontmatter": "---\n---\nBody\n---\nMore\n",
            "empty_inline_list": "---\nagents: []\n---\nBody\n",
            "empty_agents_key": "---\nagents:\n---\nBody\n",
            "scalar_agents": "---\nagents: orchestrator\n---\nBody\n",
            "bool_item": "---\nagents: [true]\n---\nBody\n",
            "null_item": "---\nagents: [null]\n---\nBody\n",
            "duplicate_agent": "---\nagents: [orchestrator, orchestrator]\n---\nBody\n",
            "invalid_slug": "---\nagents: [../evil]\n---\nBody\n",
            "duplicate_key": "---\nagents: [orchestrator]\nagents: [advisor]\n---\nBody\n",
            "unknown_key": "---\nscope: global\n---\nBody\n",
            "tabs": "---\nagents:\n\t- orchestrator\n---\nBody\n",
            "mixed_tabs": "---\nagents:\n \t- orchestrator\n---\nBody\n",
            "empty_body": "---\nagents: [orchestrator]\n---\n   \n",
        }
        for label, content in cases.items():
            with self.subTest(case=label):
                p = _write_text(self.root / f"bad-{label}.md", content)
                with self.assertRaises(ValueError) as ctx:
                    setup_agents.parse_rule_source(p)
                if label in ("tabs", "mixed_tabs"):
                    self.assertIn("tabs", str(ctx.exception))

    def test_partition_rules_for_harness(self) -> None:
        agents = [
            self._agent("orchestrator", "primary"),
            self._agent("advisor", "subagent"),
            self._agent("explorer", "subagent"),
        ]
        r_global = setup_agents.RuleSource("global", "G", self.root / "global.md", agents=None)
        r_primary = setup_agents.RuleSource(
            "primary-mix", "P", self.root / "primary-mix.md", agents=("orchestrator", "advisor")
        )
        r_sub = setup_agents.RuleSource(
            "sub-only", "S", self.root / "sub-only.md", agents=("explorer", "advisor")
        )
        rules = [r_global, r_primary, r_sub]

        for harness in ("opencode", "antigravity"):
            with self.subTest(harness=harness):
                g_rules, p_rules = setup_agents._partition_rules_for_harness(harness, agents, rules)
                self.assertEqual([r.name for r in g_rules], ["global"])
                self.assertEqual([r.name for r in p_rules["orchestrator"]], ["primary-mix"])
                self.assertEqual([r.name for r in p_rules["advisor"]], ["primary-mix", "sub-only"])
                self.assertEqual([r.name for r in p_rules["explorer"]], ["sub-only"])

        for harness in ("claude", "codex"):
            with self.subTest(harness=harness):
                g_rules, p_rules = setup_agents._partition_rules_for_harness(harness, agents, rules)
                self.assertEqual([r.name for r in g_rules], ["global", "primary-mix"])
                self.assertNotIn("orchestrator", p_rules)
                self.assertEqual([r.name for r in p_rules["advisor"]], ["sub-only"])
                self.assertEqual([r.name for r in p_rules["explorer"]], ["sub-only"])

        for harness in ("claude", "codex"):
            with self.subTest(empty_agents_harness=harness):
                with self.assertRaises(ValueError):
                    setup_agents._partition_rules_for_harness(harness, [], [r_sub])

    def test_empty_global_rules_clears_managed_blocks_and_prunes(self) -> None:
        home = self.root / "home"
        agents = [self._agent("orchestrator", "primary"), self._agent("sub", "subagent")]
        models_cfg = {h: {"orchestrator": "m1", "sub": "m1"} for h in setup_agents.ALL_TARGETS}
        models_path = self.root / "models.yaml"
        scoped_only = [
            setup_agents.RuleSource(
                "sub-only", "Scoped rule.", self.root / "sub-only.md", agents=("sub",)
            )
        ]

        # OpenCode & Codex: clear pre-existing managed block while keeping user prose
        oc_md = _write_text(
            home / ".config" / "opencode" / "AGENTS.md",
            f"User intro.\n\n{setup_agents.BLOCK_BEGIN}\nOld rule\n{setup_agents.BLOCK_END}\n\nUser footer.\n",
        )
        cx_md = _write_text(
            home / ".codex" / "AGENTS.md",
            f"Codex note.\n{setup_agents.BLOCK_BEGIN}\nOld codex\n{setup_agents.BLOCK_END}\n",
        )
        inst = setup_agents.Installer()
        with contextlib.redirect_stdout(io.StringIO()):
            setup_agents.install_opencode(
                home, agents, scoped_only, models_cfg, models_path, inst,
                do_agents=True, do_rules=True, prune=True, agy_model_mode="tier",
            )
            setup_agents.install_codex(
                home, agents, scoped_only, models_cfg, models_path, inst,
                do_agents=True, do_rules=True, prune=True, agy_model_mode="tier",
            )
        oc_after = oc_md.read_text(encoding="utf-8")
        cx_after = cx_md.read_text(encoding="utf-8")
        self.assertNotIn(setup_agents.BLOCK_BEGIN, oc_after)
        self.assertIn("User intro.", oc_after)
        self.assertIn("User footer.", oc_after)
        self.assertNotIn(setup_agents.BLOCK_BEGIN, cx_after)
        self.assertIn("Codex note.", cx_after)

        check_inst = setup_agents.Installer(check=True)
        with contextlib.redirect_stdout(io.StringIO()):
            setup_agents.install_opencode(
                home, agents, scoped_only, models_cfg, models_path, check_inst,
                do_agents=True, do_rules=True, prune=True, agy_model_mode="tier",
            )
            setup_agents.install_codex(
                home, agents, scoped_only, models_cfg, models_path, check_inst,
                do_agents=True, do_rules=True, prune=True, agy_model_mode="tier",
            )
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(setup_agents._finish_installer_summary(check_inst), 0)

        # Orphan BLOCK_END must still raise ValueError when global_rules is empty
        orphan_home = self.root / "orphan-home"
        _write_text(
            orphan_home / ".config" / "opencode" / "AGENTS.md",
            f"User prose.\n{setup_agents.BLOCK_END}\n",
        )
        _write_text(
            orphan_home / ".codex" / "AGENTS.md",
            f"User prose.\n{setup_agents.BLOCK_END}\n",
        )
        for fn in (setup_agents.install_opencode, setup_agents.install_codex):
            with self.subTest(orphan_end=fn.__name__):
                with contextlib.redirect_stdout(io.StringIO()):
                    with self.assertRaises(ValueError):
                        fn(
                            orphan_home, agents, scoped_only, models_cfg, models_path,
                            setup_agents.Installer(),
                            do_agents=False, do_rules=True, prune=False, agy_model_mode="tier",
                        )

        # Absent AGENTS.md must not be created when global_rules is empty
        absent_home = self.root / "absent-home"
        inst_absent = setup_agents.Installer()
        with contextlib.redirect_stdout(io.StringIO()):
            setup_agents.install_opencode(
                absent_home, agents, scoped_only, models_cfg, models_path, inst_absent,
                do_agents=False, do_rules=True, prune=False, agy_model_mode="tier",
            )
            setup_agents.install_codex(
                absent_home, agents, scoped_only, models_cfg, models_path, inst_absent,
                do_agents=False, do_rules=True, prune=False, agy_model_mode="tier",
            )
        self.assertFalse((absent_home / ".config" / "opencode" / "AGENTS.md").exists())
        self.assertFalse((absent_home / ".codex" / "AGENTS.md").exists())

        # Claude & Antigravity: stale managed rules pruned under --prune when global_rules is empty
        stale_claude = _write_text(
            home / ".claude" / "rules" / "old.md",
            f"<!-- {setup_agents.MANAGED_TAG} from old.md -->\nOld\n",
        )
        stale_agy = _write_text(
            home / ".gemini" / "config" / "rules" / "old.md",
            f"---\n# {setup_agents.MANAGED_TAG} from old.md\ntrigger: always_on\n---\nOld\n",
        )
        inst_prune = setup_agents.Installer()
        with contextlib.redirect_stdout(io.StringIO()):
            setup_agents.install_claude(
                home, agents, [], models_cfg, models_path, inst_prune,
                do_agents=False, do_rules=True, prune=True, agy_model_mode="tier",
            )
            setup_agents.install_antigravity(
                home, agents, [], models_cfg, models_path, inst_prune,
                do_agents=False, do_rules=True, prune=True, agy_model_mode="tier",
            )
        self.assertFalse(stale_claude.exists())
        self.assertFalse(stale_agy.exists())

    def test_no_rules_still_compiles_scoped_rules_and_skips_agy_limit(self) -> None:
        home = self.root / "home"
        agent_dir = self.root / "agents"
        rule_dir = self.root / "rules"
        skill_dir = self.root / "skills"
        skill_dir.mkdir()
        _write_text(
            agent_dir / "orchestrator.md",
            '---\ndescription: "Orch"\nmode: primary\npermissions: []\n---\nBase\n',
        )
        _write_text(
            rule_dir / "scoped.md",
            "---\nagents: [orchestrator]\n---\nScoped instructions.\n",
        )
        _write_text(
            rule_dir / "huge.md",
            "A" * (setup_agents.AGY_RULE_BYTE_LIMIT + 500) + "\n",
        )
        models_path = _write_text(
            self.root / "models.yaml",
            "agents:\n  antigravity:\n    orchestrator: google-ai/gemini-4-neon#high\n",
        )
        skills_cfg_path = _write_text(self.root / "skills.yaml", "default_enabled: false\n")

        stderr = io.StringIO()
        with mock.patch.object(setup_agents, "AGENT_SOURCES_DIR", agent_dir), \
             mock.patch.object(setup_agents, "RULE_SOURCES_DIR", rule_dir), \
             mock.patch.object(setup_agents, "SKILL_SOURCES_DIR", skill_dir), \
             contextlib.redirect_stderr(stderr), \
             contextlib.redirect_stdout(io.StringIO()):
            rc = setup_agents.main(
                [
                    "--home", str(home),
                    "--targets", "antigravity",
                    "--models", str(models_path),
                    "--skills-config", str(skills_cfg_path),
                    "--no-rules",
                    "--no-skills",
                ]
            )
        self.assertEqual(rc, 0, stderr.getvalue())
        orch = (home / ".gemini" / "config" / "agents" / "orchestrator.md").read_text(encoding="utf-8")
        self.assertIn("<!-- rule: scoped -->\nScoped instructions.", orch)
        self.assertFalse((home / ".gemini" / "config" / "rules").exists())

    def test_agy_rule_byte_limit_unit_and_upfront_abort(self) -> None:
        header = f"---\n# {setup_agents.MANAGED_TAG} from lim.md\ntrigger: always_on\n---\n"
        # Account for trailing newline added by render_agy_rule
        exact_body = "x" * (setup_agents.AGY_RULE_BYTE_LIMIT - len(header.encode("utf-8")) - 1)
        exact_rule = setup_agents.RuleSource("lim", exact_body, self.root / "lim.md")
        rendered = setup_agents.render_agy_rule(exact_rule)
        self.assertEqual(len(rendered.encode("utf-8")), setup_agents.AGY_RULE_BYTE_LIMIT)

        too_big = setup_agents.RuleSource("lim", exact_body + "x", self.root / "lim.md")
        with self.assertRaises(ValueError):
            setup_agents.render_agy_rule(too_big)

        home = self.root / "home"
        agent_dir = self.root / "agents"
        rule_dir = self.root / "rules"
        skill_dir = self.root / "skills"
        skill_dir.mkdir()
        _write_text(
            agent_dir / "orchestrator.md",
            '---\ndescription: "Orch"\nmode: primary\npermissions: []\n---\nBase\n',
        )
        _write_text(rule_dir / "huge.md", "y" * (setup_agents.AGY_RULE_BYTE_LIMIT + 1) + "\n")
        models_path = _write_text(
            self.root / "models.yaml",
            (
                "agents:\n"
                "  opencode:\n    orchestrator: anthropic/claude-sonnet-4\n"
                "  claude:\n    orchestrator: sonnet\n"
                "  codex:\n    orchestrator: openai/gpt-5\n"
                "  antigravity:\n    orchestrator: google-ai/gemini-4-neon#high\n"
            ),
        )
        skills_cfg_path = _write_text(self.root / "skills.yaml", "default_enabled: false\n")

        stderr = io.StringIO()
        with mock.patch.object(setup_agents, "AGENT_SOURCES_DIR", agent_dir), \
             mock.patch.object(setup_agents, "RULE_SOURCES_DIR", rule_dir), \
             mock.patch.object(setup_agents, "SKILL_SOURCES_DIR", skill_dir), \
             contextlib.redirect_stderr(stderr), \
             contextlib.redirect_stdout(io.StringIO()):
            rc = setup_agents.main(
                [
                    "--home", str(home),
                    "--targets", "opencode,claude,codex,antigravity",
                    "--models", str(models_path),
                    "--skills-config", str(skills_cfg_path),
                    "--no-skills",
                ]
            )
        self.assertEqual(rc, 1)
        self.assertIn("byte", stderr.getvalue())
        self.assertFalse(home.exists())

    def test_update_managed_block_rejects_bad_markers(self) -> None:
        B = setup_agents.BLOCK_BEGIN
        E = setup_agents.BLOCK_END
        bad_existing = [
            f"pre\n{B}\nunclosed\n",
            f"pre\n{E}\nno begin\n",
            f"{B}\na\n{E}\n{B}\nb\n{E}\n",
            f"{E}\nreversed\n{B}\n",
        ]
        for existing in bad_existing:
            with self.subTest(existing=existing):
                with self.assertRaises(ValueError):
                    setup_agents.update_managed_block(existing, "payload")
        for bad_payload in (f"before {B} after", f"before {E} after"):
            with self.subTest(payload=bad_payload):
                with self.assertRaises(ValueError):
                    setup_agents.update_managed_block(None, bad_payload)


class LocalConcurrencyAndAgyModeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _agent(self, name: str, mode: str, perms=()) -> setup_agents.AgentSource:
        return setup_agents.AgentSource(
            name=name,
            description=f"{name} desc",
            mode=mode,
            permissions=tuple(perms),
            body="Body.",
            source_path=self.root / f"{name}.md",
        )

    def test_local_provider_injects_concurrency_across_all_renderers(self) -> None:
        P = setup_agents.Permission
        agents = [
            self._agent("orchestrator", "primary", [P("shell", "*", "ask")]),
            self._agent("local-a", "subagent", [P("shell", "*", "ask")]),
            self._agent("local-b", "subagent", [P("shell", "*", "ask")]),
            self._agent("cloud-sub", "subagent", [P("shell", "*", "ask")]),
        ]
        local_models = {
            h: {
                "orchestrator": "anthropic/claude-sonnet-4#high",
                "local-a": "local/llama-server",
                "local-b": "LOCAL/foo",
                "cloud-sub": "anthropic/claude-sonnet-4#low",
            }
            for h in setup_agents.ALL_TARGETS
        }
        cloud_models = {
            h: {a.name: "anthropic/claude-sonnet-4#high" for a in agents}
            for h in setup_agents.ALL_TARGETS
        }
        models_path = self.root / "models.yaml"

        install_specs = [
            ("opencode", setup_agents.install_opencode, Path(".config/opencode/agents/orchestrator.md")),
            ("claude", setup_agents.install_claude, Path(".claude/agents/orchestrator.md")),
            ("codex", setup_agents.install_codex, Path(".codex/agents/orchestrator.toml")),
            ("antigravity", setup_agents.install_antigravity, Path(".gemini/config/agents/orchestrator.md")),
        ]
        for harness, fn, rel_out in install_specs:
            with self.subTest(harness=harness, case="local"):
                home = self.root / f"local-{harness}"
                inst = setup_agents.Installer()
                with contextlib.redirect_stdout(io.StringIO()):
                    fn(
                        home=home, agents=agents, rules=[], models_cfg=local_models,
                        models_path=models_path, installer=inst,
                        do_agents=True, do_rules=False, prune=False, agy_model_mode="tier",
                    )
                text = (home / rel_out).read_text(encoding="utf-8")
                self.assertIn("\n## Local runtime concurrency\n", text)
                conc_section = text.split("\n## Local runtime concurrency\n", 1)[1]
                self.assertIn("`local-a`, `local-b`", conc_section)
                self.assertNotIn("`cloud-sub`", conc_section)
                self.assertIn("never in parallel with themselves or with each other", conc_section)
                self.assertIn("even across independent repositories", conc_section)

            with self.subTest(harness=harness, case="cloud_only"):
                home = self.root / f"cloud-{harness}"
                inst = setup_agents.Installer()
                with contextlib.redirect_stdout(io.StringIO()):
                    fn(
                        home=home, agents=agents, rules=[], models_cfg=cloud_models,
                        models_path=models_path, installer=inst,
                        do_agents=True, do_rules=False, prune=False, agy_model_mode="tier",
                    )
                text = (home / rel_out).read_text(encoding="utf-8")
                self.assertNotIn("## Local runtime concurrency", text)

        # Whitespace-padded shell_denied_subagents normalized cleanly
        agy_out = setup_agents.render_agy_agent(
            agents[0],
            "google-ai/gemini-4-neon#high",
            shell_denied_subagents=["  explorer  ", "", "   ", "advisor", "explorer"],
            local_subagents=["  local-b  ", "", "   ", "local-a", "local-a"],
        )
        self.assertIn("`advisor`, `explorer`", agy_out)
        self.assertIn("`local-a`, `local-b`", agy_out)

    def test_local_implementer_simple_injects_strict_search_and_replace(self) -> None:
        P = setup_agents.Permission
        agents = [
            self._agent("orchestrator", "primary", [P("shell", "*", "ask")]),
            self._agent("explorer", "subagent", [P("shell", "*", "deny")]),
            self._agent("advisor", "subagent", [P("shell", "*", "deny")]),
            self._agent("implementer-simple", "subagent", [P("shell", "*", "ask")]),
            self._agent("implementer-complex", "subagent", [P("shell", "*", "ask")]),
        ]
        local_simple_models = {
            h: {
                "orchestrator": "anthropic/claude-sonnet-4#high",
                "explorer": "anthropic/claude-sonnet-4#low",
                "advisor": "anthropic/claude-sonnet-4#xhigh",
                "implementer-simple": "local/llama-server",
                "implementer-complex": "anthropic/claude-sonnet-4#high",
            }
            for h in setup_agents.ALL_TARGETS
        }
        local_explorer_only_models = {
            h: {
                "orchestrator": "anthropic/claude-sonnet-4#high",
                "explorer": "local/llama-server",
                "advisor": "anthropic/claude-sonnet-4#xhigh",
                "implementer-simple": "anthropic/claude-sonnet-4#low",
                "implementer-complex": "anthropic/claude-sonnet-4#high",
            }
            for h in setup_agents.ALL_TARGETS
        }
        models_path = self.root / "models.yaml"
        install_specs = [
            ("opencode", setup_agents.install_opencode, Path(".config/opencode/agents"), ".md"),
            ("claude", setup_agents.install_claude, Path(".claude/agents"), ".md"),
            ("codex", setup_agents.install_codex, Path(".codex/agents"), ".toml"),
            ("antigravity", setup_agents.install_antigravity, Path(".gemini/config/agents"), ".md"),
        ]
        for harness, fn, agents_dir, ext in install_specs:
            with self.subTest(harness=harness, case="local_implementer_simple"):
                home = self.root / f"strict-{harness}"
                inst = setup_agents.Installer()
                with contextlib.redirect_stdout(io.StringIO()):
                    fn(
                        home=home, agents=agents, rules=[], models_cfg=local_simple_models,
                        models_path=models_path, installer=inst,
                        do_agents=True, do_rules=False, prune=False, agy_model_mode="tier",
                    )
                orch = (home / agents_dir / f"orchestrator{ext}").read_text(encoding="utf-8")
                simple = (home / agents_dir / f"implementer-simple{ext}").read_text(encoding="utf-8")
                self.assertIn("\n## Local runtime concurrency\n", orch)
                self.assertIn("\n## Local strict search-and-replace\n", orch)
                self.assertIn("`simple:` and `workspace:` handoffs", orch)
                self.assertIn("\n## Local strict search-and-replace\n", simple)
                self.assertIn("without guessing or retrying", simple)
                for other in ("explorer", "advisor", "implementer-complex"):
                    other_text = (home / agents_dir / f"{other}{ext}").read_text(encoding="utf-8")
                    self.assertNotIn("\n## Local strict search-and-replace\n", other_text)
            with self.subTest(harness=harness, case="local_explorer_only"):
                home = self.root / f"exp-only-{harness}"
                inst = setup_agents.Installer()
                with contextlib.redirect_stdout(io.StringIO()):
                    fn(
                        home=home, agents=agents, rules=[], models_cfg=local_explorer_only_models,
                        models_path=models_path, installer=inst,
                        do_agents=True, do_rules=False, prune=False, agy_model_mode="tier",
                    )
                orch = (home / agents_dir / f"orchestrator{ext}").read_text(encoding="utf-8")
                simple = (home / agents_dir / f"implementer-simple{ext}").read_text(encoding="utf-8")
                self.assertIn("\n## Local runtime concurrency\n", orch)
                self.assertNotIn("\n## Local strict search-and-replace\n", orch)
                self.assertNotIn("\n## Local strict search-and-replace\n", simple)

    def test_install_antigravity_model_modes(self) -> None:
        agents = [
            self._agent("orchestrator", "primary"),
            self._agent("explorer", "subagent"),
        ]
        models_cfg = {
            "antigravity": {
                "orchestrator": "google-ai/gemini-4-neon#high",
                "explorer": "google-ai/gemini-4-helium#medium",
            }
        }
        for mode, expect_table, expect_sub_model in (
            ("tier", True, None),
            ("display", False, 'model: "Gemini Helium (Medium)"'),
            ("raw", False, 'model: "google-ai/gemini-4-helium#medium"'),
        ):
            with self.subTest(agy_model_mode=mode):
                home = self.root / f"agy-{mode}"
                inst = setup_agents.Installer()
                with contextlib.redirect_stdout(io.StringIO()):
                    setup_agents.install_antigravity(
                        home=home, agents=agents, rules=[], models_cfg=models_cfg,
                        models_path=self.root / "models.yaml", installer=inst,
                        do_agents=True, do_rules=False, prune=False, agy_model_mode=mode,
                    )
                agents_dir = home / ".gemini" / "config" / "agents"
                orch = (agents_dir / "orchestrator.md").read_text(encoding="utf-8")
                sub = (agents_dir / "explorer.md").read_text(encoding="utf-8")
                if expect_table:
                    self.assertIn("## Antigravity subagent models", orch)
                    self.assertNotIn("\nmodel:", sub)
                else:
                    self.assertNotIn("## Antigravity subagent models", orch)
                    self.assertIn(expect_sub_model, sub)


class AtomicWritesAndSkillSwapTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        for dirpath, dirnames, filenames in os.walk(self.root):
            d = Path(dirpath)
            if not d.is_symlink():
                try:
                    os.chmod(d, (d.lstat().st_mode & 0o777) | 0o700)
                except OSError:
                    pass
            for name in filenames:
                f = d / name
                if not f.is_symlink():
                    try:
                        os.chmod(f, (f.lstat().st_mode & 0o777) | 0o600)
                    except OSError:
                        pass
        self.tmp.cleanup()

    def _skill(self, name: str, files) -> setup_agents.SkillSource:
        return setup_agents.SkillSource(
            name=name,
            rel_source=name,
            source_dir=self.root / "src" / name,
            files=tuple(
                setup_agents.SkillFile(rel_path=rel, content=data, executable=exe)
                for rel, data, exe in files
            ),
        )

    def test_atomic_write_bytes_modes_cleanup_long_name_and_dangling_symlink(self) -> None:
        non_exec = self.root / "plain.txt"
        exec_file = self.root / "run.sh"
        old_umask = os.umask(0o027)
        try:
            setup_agents._atomic_write_bytes(non_exec, b"data", executable=False)
            setup_agents._atomic_write_bytes(exec_file, b"#!/bin/sh\n", executable=True)
            self.assertEqual(stat.S_IMODE(non_exec.lstat().st_mode), 0o640)
            self.assertEqual(stat.S_IMODE(exec_file.lstat().st_mode), 0o750)
        finally:
            os.umask(old_umask)

        # Zero .tmp leftovers on BaseException
        target = self.root / "keep.txt"
        target.write_bytes(b"ORIG")
        with mock.patch.object(os, "replace", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                setup_agents._atomic_write_bytes(target, b"NEW")
        self.assertEqual(target.read_bytes(), b"ORIG")
        leftovers = [p.name for p in self.root.iterdir() if p.name.startswith(".") and ".tmp." in p.name]
        self.assertEqual(leftovers, [])

        # Long filename (210 chars) without ENAMETOOLONG
        long_path = self.root / ("a" * 207 + ".md")
        self.assertEqual(len(long_path.name), 210)
        setup_agents._atomic_write_bytes(long_path, b"long-ok")
        self.assertEqual(long_path.read_bytes(), b"long-ok")

        # Atomic dangling-symlink replacement without touching symlink target
        missing_target = self.root / "never-created.txt"
        dangling = self.root / "dangling.md"
        dangling.symlink_to(missing_target)
        setup_agents._atomic_write_bytes(dangling, b"replaced")
        self.assertFalse(dangling.is_symlink())
        self.assertEqual(dangling.read_bytes(), b"replaced")
        self.assertFalse(missing_target.exists())

    def test_installer_write_directory_collision(self) -> None:
        colliding_dir = self.root / "dir-at-file-path"
        colliding_dir.mkdir()
        inst = setup_agents.Installer()
        with contextlib.redirect_stdout(io.StringIO()):
            inst.write(colliding_dir, "content")
        self.assertEqual(inst.conflicts, [colliding_dir])
        self.assertTrue(colliding_dir.is_dir())

    def test_sync_skill_type_transitions(self) -> None:
        dest = self.root / "skills" / "trans"
        skill_v1 = self._skill(
            "trans",
            [
                ("SKILL.md", b"---\nname: trans\n---\nv1\n", False),
                ("foo", b"was-file", False),
                ("bar/old.txt", b"was-dir", False),
            ],
        )
        inst = setup_agents.Installer()
        with contextlib.redirect_stdout(io.StringIO()):
            inst.sync_skill(dest, skill_v1)

        # Plant a symlink at baz inside installed skill dir
        (dest / "baz").symlink_to(self.root / "nowhere")

        skill_v2 = self._skill(
            "trans",
            [
                ("SKILL.md", b"---\nname: trans\n---\nv2\n", False),
                ("foo/new.txt", b"now-dir", False),
                ("baz/new.txt", b"now-real-dir", False),
                ("bar", b"#!/bin/sh\necho ok\n", True),
            ],
        )
        with contextlib.redirect_stdout(io.StringIO()):
            inst.sync_skill(dest, skill_v2)

        self.assertTrue((dest / "foo").is_dir())
        self.assertEqual((dest / "foo" / "new.txt").read_bytes(), b"now-dir")
        self.assertFalse((dest / "baz").is_symlink())
        self.assertTrue((dest / "baz").is_dir())
        self.assertEqual((dest / "baz" / "new.txt").read_bytes(), b"now-real-dir")
        self.assertTrue((dest / "bar").is_file())
        self.assertTrue(bool((dest / "bar").lstat().st_mode & 0o100))

        check_inst = setup_agents.Installer(check=True)
        with contextlib.redirect_stdout(io.StringIO()):
            check_inst.sync_skill(dest, skill_v2)
        self.assertEqual(check_inst.drifted, [])
        self.assertEqual(check_inst.missing, [])
        self.assertEqual(check_inst.conflicts, [])
        self.assertEqual(check_inst.unchanged, [dest])

    def test_sync_skill_force_rollback_and_readonly_unmanaged_cleanup(self) -> None:
        parent = self.root / "skills"
        dest = parent / "user-skill"
        _write_text(dest / "notes.txt", "USER DATA")
        skill = self._skill("user-skill", [("SKILL.md", b"---\nname: user-skill\n---\nNew\n", False)])

        real_replace = os.replace
        calls = {"n": 0}

        def fail_second_replace(src, dst):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("simulated swap failure")
            return real_replace(src, dst)

        inst_rb = setup_agents.Installer(force=True)
        with mock.patch.object(os, "replace", side_effect=fail_second_replace):
            with contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(OSError):
                    inst_rb.sync_skill(dest, skill)
        self.assertTrue(dest.is_dir())
        self.assertEqual((dest / "notes.txt").read_text(encoding="utf-8"), "USER DATA")
        leftovers = [p.name for p in parent.iterdir() if p.name.startswith(".")]
        self.assertEqual(leftovers, [])

        # Read-only unmanaged subdir (0o444 file / 0o555 dir) replaced cleanly with --force
        ro_sub = dest / "ro_sub"
        ro_file = _write_text(ro_sub / "ro.txt", "readonly")
        os.chmod(ro_file, 0o444)
        os.chmod(ro_sub, 0o555)
        inst_force = setup_agents.Installer(force=True)
        with contextlib.redirect_stdout(io.StringIO()):
            inst_force.sync_skill(dest, skill)
        self.assertTrue(setup_agents._has_skill_marker(dest))
        self.assertFalse(ro_sub.exists())
        leftovers_after = [p.name for p in parent.iterdir() if p.name.startswith(".")]
        self.assertEqual(leftovers_after, [])


class ModelsTomlAndWatchHardeningTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_load_models_yaml_validation_errors(self) -> None:
        cases = {
            "unknown_top_key": "extra: true\nagents:\n  claude:\n    orch: sonnet\n",
            "unknown_harness": "agents:\n  bogus:\n    orch: sonnet\n",
            "alias_collision": (
                "agents:\n"
                "  agy:\n    orch: google-ai/gemini-4-neon#high\n"
                "  antigravity:\n    orch: google-ai/gemini-4-neon#high\n"
            ),
            "duplicate_harness": (
                "agents:\n"
                "  claude:\n    a: sonnet\n"
                "  claude:\n    b: opus\n"
            ),
            "duplicate_agent": "agents:\n  claude:\n    a: sonnet\n    a: opus\n",
            "unexpected_indent_after_scalar": (
                "agents:\n"
                "  claude:\n"
                "    a: sonnet\n"
                "      b: opus\n"
            ),
            "invalid_agent_slug": "agents:\n  claude:\n    ../evil: sonnet\n",
            "tabs_harness": "agents:\n \tclaude:\n    worker: sonnet#high\n",
            "tabs_agent": "agents:\n  claude:\n  \tworker: sonnet#high\n",
        }
        for label, content in cases.items():
            with self.subTest(case=label):
                p = _write_text(self.root / f"models-{label}.yaml", content)
                with self.assertRaises(ValueError) as ctx:
                    setup_agents.load_models_yaml(p)
                if label in ("tabs_harness", "tabs_agent"):
                    self.assertIn("tabs", str(ctx.exception))

        skills_tabs = _write_text(
            self.root / "skills-mixed-tabs.yaml",
            "agents:\n \torchestrator: [pr]\n",
        )
        with self.assertRaises(ValueError) as ctx:
            setup_agents.load_skills_config(skills_tabs)
        self.assertIn("tabs", str(ctx.exception))

    def test_run_sync_rejects_unknown_model_and_rule_agents(self) -> None:
        home = self.root / "home"
        agent_dir = self.root / "agents"
        rule_dir = self.root / "rules"
        skill_dir = self.root / "skills"
        rule_dir.mkdir()
        skill_dir.mkdir()
        _write_text(
            agent_dir / "orch.md",
            '---\ndescription: "Orch"\nmode: primary\npermissions: []\n---\nBody\n',
        )
        skills_cfg_path = _write_text(self.root / "skills.yaml", "default_enabled: false\n")

        bad_models = _write_text(
            self.root / "bad-models.yaml",
            "agents:\n  claude:\n    orch: opus\n    stale: sonnet\n",
        )
        stderr = io.StringIO()
        with mock.patch.object(setup_agents, "AGENT_SOURCES_DIR", agent_dir), \
             mock.patch.object(setup_agents, "RULE_SOURCES_DIR", rule_dir), \
             mock.patch.object(setup_agents, "SKILL_SOURCES_DIR", skill_dir), \
             contextlib.redirect_stderr(stderr), \
             contextlib.redirect_stdout(io.StringIO()):
            rc = setup_agents.main(
                [
                    "--home", str(home),
                    "--targets", "claude",
                    "--models", str(bad_models),
                    "--skills-config", str(skills_cfg_path),
                    "--no-skills",
                ]
            )
        self.assertEqual(rc, 1)
        self.assertIn("stale", stderr.getvalue())
        self.assertFalse(home.exists())

        _write_text(rule_dir / "bad.md", "---\nagents: [ghost]\n---\nBody\n")
        good_models = _write_text(
            self.root / "good-models.yaml",
            "agents:\n  claude:\n    orch: opus\n",
        )
        stderr_rule = io.StringIO()
        with mock.patch.object(setup_agents, "AGENT_SOURCES_DIR", agent_dir), \
             mock.patch.object(setup_agents, "RULE_SOURCES_DIR", rule_dir), \
             mock.patch.object(setup_agents, "SKILL_SOURCES_DIR", skill_dir), \
             contextlib.redirect_stderr(stderr_rule), \
             contextlib.redirect_stdout(io.StringIO()):
            rc = setup_agents.main(
                [
                    "--home", str(home),
                    "--targets", "claude",
                    "--models", str(good_models),
                    "--skills-config", str(skills_cfg_path),
                    "--no-agents",
                    "--no-skills",
                ]
            )
        self.assertEqual(rc, 1)
        self.assertIn("ghost", stderr_rule.getvalue())
        self.assertFalse(home.exists())

    def test_upfront_codex_toml_validation_and_del_escape(self) -> None:
        self.assertEqual(setup_agents._toml_str("a\x7fb"), '"a\\u007fb"')
        with self.assertRaises(ValueError):
            setup_agents._toml_multiline("a\x0cb")

        parsed_ff_rule = setup_agents.parse_rule_source(
            _write_text(self.root / "ff-rule.md", "---\nagents: [sub]\n---\nBad\x0crule\n")
        )
        self.assertIn("\x0c", parsed_ff_rule.content)

        models_yaml = (
            "agents:\n"
            "  opencode:\n    orch: anthropic/claude-sonnet-4\n    sub: anthropic/claude-sonnet-4\n"
            "  claude:\n    orch: sonnet\n    sub: sonnet\n"
            "  codex:\n    orch: openai/gpt-5\n    sub: openai/gpt-5\n"
        )
        cases = [
            ("body_ctrl", '---\ndescription: "Orch"\nmode: primary\npermissions: []\n---\nBad\x0cbody\n', None),
            (
                "rule_ctrl",
                '---\ndescription: "Orch"\nmode: primary\npermissions: []\n---\nOK\n',
                "---\nagents: [sub]\n---\nBad\x0crule\n",
            ),
            ("desc_del", '---\ndescription: "Orch\x7f"\nmode: primary\npermissions: []\n---\nOK\n', None),
        ]
        for label, agent_text, rule_text in cases:
            with self.subTest(case=label):
                case_root = self.root / label
                home = case_root / "home"
                agent_dir = case_root / "agents"
                rule_dir = case_root / "rules"
                skill_dir = case_root / "skills"
                rule_dir.mkdir(parents=True)
                skill_dir.mkdir(parents=True)
                _write_text(agent_dir / "orch.md", agent_text)
                _write_text(
                    agent_dir / "sub.md",
                    '---\ndescription: "Sub"\nmode: subagent\npermissions: []\n---\nOK\n',
                )
                if rule_text is not None:
                    _write_text(rule_dir / "r.md", rule_text)
                models_path = _write_text(case_root / "models.yaml", models_yaml)
                skills_cfg_path = _write_text(case_root / "skills.yaml", "default_enabled: false\n")

                stderr = io.StringIO()
                with mock.patch.object(setup_agents, "AGENT_SOURCES_DIR", agent_dir), \
                     mock.patch.object(setup_agents, "RULE_SOURCES_DIR", rule_dir), \
                     mock.patch.object(setup_agents, "SKILL_SOURCES_DIR", skill_dir), \
                     contextlib.redirect_stderr(stderr), \
                     contextlib.redirect_stdout(io.StringIO()):
                    rc = setup_agents.main(
                        [
                            "--home", str(home),
                            "--targets", "opencode,claude,codex",
                            "--models", str(models_path),
                            "--skills-config", str(skills_cfg_path),
                            "--no-skills",
                        ]
                    )
                self.assertEqual(rc, 1)
                self.assertFalse(home.exists())

    def test_snapshot_mtimes_and_watch_resilience(self) -> None:
        agent_dir = self.root / "agents"
        rule_dir = self.root / "rules"
        skill_dir = self.root / "skills"
        rule_dir.mkdir()
        skill_dir.mkdir()
        good_agent = _write_text(agent_dir / "good.md", "ok")
        bad_agent = _write_text(agent_dir / "bad.md", "vanishing")
        models_path = _write_text(self.root / "models.yaml", "agents: {}\n")
        skills_cfg_path = _write_text(self.root / "skills.yaml", "default_enabled: false\n")

        orig_stat = Path.stat

        def flaky_stat(self_path, *args, **kwargs):
            if self_path == bad_agent:
                raise OSError("transient stat error")
            return orig_stat(self_path, *args, **kwargs)

        with mock.patch.object(setup_agents, "AGENT_SOURCES_DIR", agent_dir), \
             mock.patch.object(setup_agents, "RULE_SOURCES_DIR", rule_dir), \
             mock.patch.object(setup_agents, "SKILL_SOURCES_DIR", skill_dir), \
             mock.patch.object(Path, "stat", flaky_stat):
            snap = setup_agents.snapshot_mtimes(models_path, skills_cfg_path)
        self.assertIn(good_agent, snap)
        self.assertNotIn(bad_agent, snap)

        # --watch survives transient OSError and logs non-zero run_sync exit code to stderr
        stderr = io.StringIO()
        snap_side_effect = [
            {good_agent: 1.0},
            OSError("transient watch failure"),
            {good_agent: 2.0},
        ]
        sleep_side_effect = [None, None, KeyboardInterrupt()]
        with mock.patch.object(setup_agents, "run_sync", side_effect=[0, 1]) as mock_sync, \
             mock.patch.object(setup_agents, "snapshot_mtimes", side_effect=snap_side_effect), \
             mock.patch.object(setup_agents.time, "sleep", side_effect=sleep_side_effect), \
             contextlib.redirect_stderr(stderr), \
             contextlib.redirect_stdout(io.StringIO()):
            rc = setup_agents.main(
                [
                    "--home", str(self.root / "home"),
                    "--targets", "claude",
                    "--models", str(models_path),
                    "--skills-config", str(skills_cfg_path),
                    "--no-skills",
                    "--watch",
                ]
            )
        self.assertEqual(rc, 0)
        self.assertEqual(mock_sync.call_count, 2)
        err_text = stderr.getvalue()
        self.assertIn("transient watch failure", err_text)
        self.assertIn("exited with code 1", err_text)


class RenameRegressionTests(unittest.TestCase):
    def test_protected_edit_denies_and_agy_wrapper_target_agent_setup(self) -> None:
        expected_resources = {
            "*agent-setup/agent-sources/*",
            "*agent-setup/rule-sources/*",
            "*agent-setup/setup-agents.py",
            "*agent-setup/models.yaml",
            "*agent-setup/agy-default.zsh",
            "*agent-setup/SKILLS-INDEX.md",
            "*agent-setup/skills/*",
        }
        agents = {a.name: a for a in setup_agents.load_agents(REPO_ROOT / "agent-sources")}
        for name in ("implementer-complex", "implementer-simple"):
            with self.subTest(agent=name):
                edit_denies = {
                    p.resource
                    for p in agents[name].permissions
                    if p.action == "edit" and p.effect == "deny"
                }
                self.assertTrue(expected_resources.issubset(edit_denies))
                self.assertFalse(any("ai-agents" in r for r in edit_denies))

        wrapper = setup_agents.render_agy_wrapper("orchestrator", "google-ai/gemini-4-neon#high")
        self.assertIn("source ~/agent-setup/agy-default.zsh", wrapper)
        self.assertNotIn("source ~/ai-agents/", wrapper)

    def test_upgrade_over_legacy_ai_agents_home_is_conflict_free_and_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            for agents_md in (
                home / ".config" / "opencode" / "AGENTS.md",
                home / ".codex" / "AGENTS.md",
            ):
                _write_text(
                    agents_md,
                    (
                        "Personal note.\n\n"
                        f"{setup_agents.BLOCK_BEGIN}\n"
                        "Old ~/ai-agents/models.yaml rule\n"
                        f"{setup_agents.BLOCK_END}\n"
                    ),
                )
            _write_text(
                home / ".config" / "opencode" / "agents" / "implementer-complex.md",
                (
                    f"---\n# {setup_agents.MANAGED_TAG} from implementer-complex.md + models.yaml\n"
                    'permissions:\n  - { action: edit, resource: "*ai-agents/setup-agents.py", effect: deny }\n---\nOld\n'
                ),
            )
            for skill_dir in (
                home / ".agents" / "skills" / "humanizer",
                home / ".claude" / "skills" / "humanizer",
            ):
                _write_text(skill_dir / "SKILL.md", "---\nname: humanizer\n---\nOld ~/ai-agents/\n")
                _write_text(
                    skill_dir / setup_agents.SKILL_MARKER_FILE,
                    f'{{"managed_by": "{setup_agents.MANAGED_TAG}"}}\n',
                )

            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc_sync = setup_agents.main(["--home", str(home)])
                rc_check = setup_agents.main(["--home", str(home), "--check"])
            self.assertEqual(rc_sync, 0)
            self.assertEqual(rc_check, 0)

            for agents_md in (
                home / ".config" / "opencode" / "AGENTS.md",
                home / ".codex" / "AGENTS.md",
            ):
                text = agents_md.read_text(encoding="utf-8")
                self.assertEqual(text.count(setup_agents.BLOCK_BEGIN), 1)
                self.assertIn("Personal note.", text)
                self.assertNotIn("~/ai-agents/models.yaml", text)

            codex_agents_md = (home / ".codex" / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("~/agent-setup/models.yaml", codex_agents_md)
            oc_orch = (home / ".config" / "opencode" / "agents" / "orchestrator.md").read_text(
                encoding="utf-8"
            )
            self.assertIn("~/agent-setup/models.yaml", oc_orch)
            self.assertNotIn("~/ai-agents/models.yaml", oc_orch)

            oc_impl = (home / ".config" / "opencode" / "agents" / "implementer-complex.md").read_text(
                encoding="utf-8"
            )
            self.assertIn("*agent-setup/setup-agents.py", oc_impl)
            self.assertNotIn("*ai-agents/", oc_impl)

            for skill_md in (
                home / ".agents" / "skills" / "humanizer" / "SKILL.md",
                home / ".claude" / "skills" / "humanizer" / "SKILL.md",
            ):
                skill_text = skill_md.read_text(encoding="utf-8")
                self.assertIn("name: humanizer", skill_text)
                self.assertNotIn("~/ai-agents/", skill_text)


class SkillsProfileAndIncludePathsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _make_agent(self, agent_dir: Path, name: str, mode: str = "subagent") -> None:
        _write_text(
            agent_dir / f"{name}.md",
            f'---\ndescription: "{name}"\nmode: {mode}\npermissions: []\n---\nBody\n',
        )

    def _make_models(self, path: Path, agent_names) -> Path:
        lines = ["agents:"]
        for harness, model in (
            ("opencode", "anthropic/claude-sonnet-4#high"),
            ("claude", "claude-sonnet-4"),
            ("codex", "gpt-5#high"),
            ("antigravity", "google-ai/gemini-2.5-pro#high"),
        ):
            lines.append(f"  {harness}:")
            for name in agent_names:
                lines.append(f"    {name}: {model}")
        return _write_text(path, "\n".join(lines) + "\n")

    def test_skills_index_non_default_profile_header_and_apply_hints(self) -> None:
        agent_dir = self.root / "agents"
        self._make_agent(agent_dir, "orchestrator", mode="primary")
        rules_dir = self.root / "rules"
        rules_dir.mkdir()
        skills_root = self.root / "skills"
        _make_skill(skills_root, "alpha", "alpha")
        _make_skill(skills_root, "beta", "beta")
        cfg_path = _write_text(
            self.root / "skills.yaml",
            (
                "default_enabled: false\n"
                "agents:\n"
                "  orchestrator: [alpha]\n"
                "profile:\n"
                "  focus:\n"
                "    orchestrator: [beta]\n"
            ),
        )
        home = self.root / "home"
        with mock.patch.object(setup_agents, "AGENT_SOURCES_DIR", agent_dir), \
             mock.patch.object(setup_agents, "RULE_SOURCES_DIR", rules_dir), \
             mock.patch.object(setup_agents, "SKILL_SOURCES_DIR", skills_root), \
             contextlib.redirect_stdout(io.StringIO()) as stdout:
            rc = setup_agents.main(
                [
                    "--home", str(home),
                    "--skills-config", str(cfg_path),
                    "--no-agents",
                    "--no-rules",
                    "--profile", "focus",
                ]
            )
        self.assertEqual(rc, 0)
        self.assertIn("profile=focus", stdout.getvalue())
        index_path = home / "SKILLS-INDEX.md"
        self.assertTrue(index_path.is_file())
        self.assertFalse((home / "skills_index.md").exists())
        text = index_path.read_text(encoding="utf-8")
        first_line = text.splitlines()[0]
        self.assertIn(setup_agents.MANAGED_TAG, first_line)
        self.assertIn("regenerate with ./setup-agents.py --profile focus", first_line)
        self.assertNotIn("--skills-index", first_line)
        self.assertIn("- **Profile:** `focus` (available: `default`, `focus`)", text)
        self.assertIn("./setup-agents.py --profile focus --prune --dry-run", text)
        self.assertIn("./setup-agents.py --profile focus --prune`", text)

    def test_include_paths_symlinked_skill_dir_ancestor_and_dedup(self) -> None:
        real_skills = self.root / "real-skills"
        _make_skill(real_skills, "custom/alpha", "alpha")
        _make_skill(real_skills, "repo/plugins/tf/skills/zeta", "zeta")
        _make_skill(real_skills, "repo/plugins/tf/skills/beta", "beta")
        sym_skills = self.root / "sym-skills"
        os.symlink(real_skills, sym_skills)
        cfg = setup_agents.SkillsConfig(
            include_paths=(
                "repo/plugins/tf/skills",
                "custom/alpha",
                "repo/plugins/tf/skills/beta",
            )
        )
        roots = setup_agents._walk_skill_roots(sym_skills, cfg)
        rels = [r.relative_to(sym_skills).as_posix() for r in roots]
        self.assertEqual(
            rels,
            [
                "custom/alpha",
                "repo/plugins/tf/skills/beta",
                "repo/plugins/tf/skills/zeta",
            ],
        )

    def test_include_paths_invalid_syntax_rejected(self) -> None:
        cfg_file = Path("skills.yaml")
        bad_paths = [
            "/etc",
            "a\\b",
            "a//b",
            "a/b//",
            ".",
            "..",
            "a/../b",
            "a/./b",
            "repo/.git",
            "repo/.hidden/skills",
            "a\nb",
            "a\x00b",
            "   ",
            "/",
            "",
        ]
        for bad in bad_paths:
            with self.subTest(raw=bad):
                with self.assertRaises(ValueError):
                    setup_agents._normalize_include_path(bad, cfg_file, 1)

    def test_include_paths_conflicts_and_filesystem_guards(self) -> None:
        # Missing skills root with include_paths vs without
        missing_root = self.root / "missing-skills"
        self.assertEqual(setup_agents._walk_skill_roots(missing_root, setup_agents.SkillsConfig()), [])
        with self.assertRaises(ValueError) as ctx:
            setup_agents._walk_skill_roots(
                missing_root,
                setup_agents.SkillsConfig(include_paths=("repo/plugins/tf/skills",)),
            )
        self.assertIn("include_paths", str(ctx.exception))

        skills = self.root / "skills"
        _make_skill(skills, "repo/plugins/tf/skills/mod", "mod")
        _make_skill(skills, "parent-skill", "parent-skill")
        _make_skill(skills, "parent-skill/nested/child", "child")
        _write_text(skills / "regular_file", "not a dir")
        outside = self.root / "outside"
        _make_skill(outside, "ext", "ext")
        os.symlink(outside, skills / "leaf_link")
        os.symlink(outside, skills / "repo/plugins/mid_link")

        # Built-in SKILL_PRUNE_DIRS ("plugins") allowed on prefix
        ok_roots = setup_agents._walk_skill_roots(
            skills,
            setup_agents.SkillsConfig(include_paths=("repo/plugins/tf/skills",)),
        )
        self.assertIn(
            "repo/plugins/tf/skills/mod",
            [r.relative_to(skills).as_posix() for r in ok_roots],
        )

        cases = [
            ("ignore_paths exact", setup_agents.SkillsConfig(ignore_paths=("repo/plugins/tf/skills",), include_paths=("repo/plugins/tf/skills",))),
            ("ignore_paths ancestor", setup_agents.SkillsConfig(ignore_paths=("repo/plugins",), include_paths=("repo/plugins/tf/skills",))),
            ("ignore_dirs conflict", setup_agents.SkillsConfig(ignore_dirs=("plugins",), include_paths=("repo/plugins/tf/skills",))),
            ("intermediate regular file", setup_agents.SkillsConfig(include_paths=("regular_file/sub",))),
            ("component symlink", setup_agents.SkillsConfig(include_paths=("repo/plugins/mid_link/ext",))),
            ("leaf symlink", setup_agents.SkillsConfig(include_paths=("leaf_link",))),
            ("intermediate ancestor SKILL.md", setup_agents.SkillsConfig(include_paths=("parent-skill/nested",))),
            ("missing target under existing root", setup_agents.SkillsConfig(include_paths=("repo/plugins/missing",))),
        ]
        for label, cfg in cases:
            with self.subTest(case=label):
                with self.assertRaises(ValueError) as err:
                    setup_agents._walk_skill_roots(skills, cfg)
                self.assertIn("include_paths", str(err.exception))

        # Case-variant ignore_paths conflict on case-insensitive filesystems
        variant = skills / "REPO/plugins/tf/skills"
        if variant.exists() and os.path.samefile(variant, skills / "repo/plugins/tf/skills"):
            with self.assertRaises(ValueError) as err:
                setup_agents._walk_skill_roots(
                    skills,
                    setup_agents.SkillsConfig(
                        ignore_paths=("REPO/plugins/tf/skills",),
                        include_paths=("repo/plugins/tf/skills",),
                    ),
                )
            self.assertIn("include_paths", str(err.exception))

    def test_skill_slug_and_profile_name_validation(self) -> None:
        # Trailing newline rejected in skills.yaml and SKILL.md
        bad_slug_cfg = _write_text(
            self.root / "bad_slug.yaml",
            'agents:\n  orchestrator:\n    - "foo\\n"\n',
        )
        with self.assertRaises(ValueError):
            setup_agents.load_skills_config(bad_slug_cfg)

        skills = self.root / "skills"
        _write_text(
            skills / "bad" / "SKILL.md",
            '---\nname: "foo\\n"\ndescription: bad\n---\nBody\n',
        )
        with self.assertRaises(ValueError):
            setup_agents._discover_and_validate_skills(skills, setup_agents.SkillsConfig())

        # Mixed-case skill slug allowed in profile
        mixed_cfg = _write_text(
            self.root / "mixed.yaml",
            "default_enabled: false\nprofile:\n  focus:\n    orchestrator: [Alpha]\n",
        )
        parsed = setup_agents.load_skills_config(mixed_cfg)
        self.assertEqual(parsed.profiles, {"focus": {"orchestrator": ("Alpha",)}})

        # Invalid profile names rejected
        for bad_name in ('default', 'Default', 'DEFAULT', 'Upper', '"../x"', '"a b"', 'true', 'null'):
            with self.subTest(profile_name=bad_name):
                bad_cfg = _write_text(
                    self.root / "bad_prof.yaml",
                    f"profile:\n  {bad_name}: {{}}\n",
                )
                with self.assertRaises(ValueError):
                    setup_agents.load_skills_config(bad_cfg)

    def test_load_skills_config_strictness(self) -> None:
        invalid_docs = {
            "dup_top_key": "default_enabled: false\ndefault_enabled: true\n",
            "bare_profile": "profile:\n",
            "bare_nested_profile": "profile:\n  p:\n  q: {}\n",
            "bare_profile_agent": "profile:\n  p:\n    advisor:\n",
            "bare_include_paths": "include_paths:\n",
        }
        for label, body in invalid_docs.items():
            with self.subTest(doc=label):
                cfg_path = _write_text(self.root / f"{label}.yaml", body)
                with self.assertRaises(ValueError):
                    setup_agents.load_skills_config(cfg_path)

        cfg_empty = setup_agents.load_skills_config(
            _write_text(self.root / "valid_empty_prof.yaml", "profile: {}\n")
        )
        self.assertEqual(cfg_empty.profiles, {})

        cfg_nested = setup_agents.load_skills_config(
            _write_text(
                self.root / "valid_nested.yaml",
                "profile:\n  empty: {}\n  p:\n    explorer: []\n",
            )
        )
        self.assertEqual(cfg_nested.profiles, {"empty": {}, "p": {"explorer": ()}})

    def test_empty_baseline_agents_validates_profile_agents_in_sync(self) -> None:
        agent_dir = self.root / "agents"
        self._make_agent(agent_dir, "orchestrator", mode="primary")
        rules_dir = self.root / "rules"
        rules_dir.mkdir()
        models_path = self._make_models(self.root / "models.yaml", ("orchestrator",))
        skills_root = self.root / "skills"
        _make_skill(skills_root, "s1", "s1")
        cfg_path = _write_text(
            self.root / "skills.yaml",
            "default_enabled: false\nagents: {}\nprofile:\n  p:\n    ghost: [s1]\n",
        )
        home = self.root / "home"
        sync_args = argparse.Namespace(
            models=models_path,
            skills_config=cfg_path,
            profile=None,
            skills_index_file=None,
            agy_model_mode="tier",
            home=home,
            dry_run=True,
            check=False,
            diff=False,
            force=False,
            prune=False,
            prune_unmanaged=False,
            no_agents=False,
            no_rules=False,
            no_skills=False,
            audit_permissions=False,
            strict_permissions=False,
        )
        with mock.patch.object(setup_agents, "AGENT_SOURCES_DIR", agent_dir), \
             mock.patch.object(setup_agents, "RULE_SOURCES_DIR", rules_dir), \
             mock.patch.object(setup_agents, "SKILL_SOURCES_DIR", skills_root):
            with self.assertRaises(ValueError) as sync_err:
                setup_agents.run_sync(sync_args, setup_agents.ALL_TARGETS)
            self.assertIn("profile.p", str(sync_err.exception))

    def test_profile_cli_edge_cases_and_g3_no_load_skills(self) -> None:
        agent_dir = self.root / "agents"
        self._make_agent(agent_dir, "orchestrator", mode="primary")
        rules_dir = self.root / "rules"
        rules_dir.mkdir()
        models_path = self._make_models(self.root / "models.yaml", ("orchestrator",))
        skills_root = self.root / "skills"
        _make_skill(skills_root, "s1", "s1")
        cfg_path = _write_text(
            self.root / "skills.yaml",
            "default_enabled: false\nagents:\n  orchestrator: [s1]\nprofile:\n  work:\n    orchestrator: []\n",
        )
        home = self.root / "home"

        with mock.patch.object(setup_agents, "AGENT_SOURCES_DIR", agent_dir), \
             mock.patch.object(setup_agents, "RULE_SOURCES_DIR", rules_dir), \
             mock.patch.object(setup_agents, "SKILL_SOURCES_DIR", skills_root):
            # run_sync backward compatibility without profile attr
            compat_ns = argparse.Namespace(
                models=models_path,
                skills_config=cfg_path,
                skills_index_file=None,
                agy_model_mode="tier",
                home=home,
                dry_run=True,
                check=False,
                diff=False,
                force=False,
                prune=False,
                prune_unmanaged=False,
                no_agents=True,
                no_rules=True,
                no_skills=False,
                audit_permissions=False,
                strict_permissions=False,
            )
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(setup_agents.run_sync(compat_ns, setup_agents.ALL_TARGETS), 0)
            self.assertNotIn("profile=", out.getvalue())

            # Removed --skills-index standalone flag exits 2 (argparse error)
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as sys_err:
                setup_agents.main(["--home", str(home), "--skills-index"])
            self.assertEqual(sys_err.exception.code, 2)

            # Invalid profile flags exit 1
            for bad_profile in ("bogus", "", "   ", " work ", "Default"):
                with self.subTest(bad_profile=bad_profile), \
                     contextlib.redirect_stderr(io.StringIO()):
                    rc = setup_agents.main(
                        [
                            "--home", str(home),
                            "--skills-config", str(cfg_path),
                            "--no-agents",
                            "--no-rules",
                            "--dry-run",
                            "--profile", bad_profile,
                        ]
                    )
                    self.assertEqual(rc, 1)

            # G3: --no-skills --no-agents --profile bogus exits 1
            with contextlib.redirect_stderr(io.StringIO()):
                rc_bad = setup_agents.main(
                    [
                        "--home", str(home),
                        "--models", str(models_path),
                        "--skills-config", str(cfg_path),
                        "--no-skills",
                        "--no-agents",
                        "--profile", "bogus",
                    ]
                )
            self.assertEqual(rc_bad, 1)

            # G3: --no-skills --no-agents --profile work succeeds without calling load_skills
            with mock.patch.object(setup_agents, "load_skills") as mock_load_skills, \
                 contextlib.redirect_stdout(io.StringIO()):
                rc_ok = setup_agents.main(
                    [
                        "--home", str(home),
                        "--models", str(models_path),
                        "--skills-config", str(cfg_path),
                        "--no-skills",
                        "--no-agents",
                        "--profile", "work",
                    ]
                )
            self.assertEqual(rc_ok, 0)
            mock_load_skills.assert_not_called()

    def test_inactive_profile_validation_and_g2_isolation(self) -> None:
        skills = self.root / "skills"
        _make_skill(skills, "alpha", "alpha")
        _make_skill(skills, "beta", "beta")
        _make_skill(skills, "gamma_lower", "gamma")
        _make_skill(skills, "gamma_upper", "Gamma")
        _make_skill(skills, "disabled_s", "disabled-s")

        # Inactive profile referencing unknown skill
        with self.assertRaises(ValueError):
            setup_agents._discover_and_validate_skills(
                skills,
                setup_agents.SkillsConfig(
                    default_enabled=False,
                    agents={"orchestrator": ("alpha",)},
                    profiles={"bad": {"orchestrator": ("missing",)}},
                ),
            )

        # Inactive profile referencing disabled skill
        with self.assertRaises(ValueError):
            setup_agents._discover_and_validate_skills(
                skills,
                setup_agents.SkillsConfig(
                    default_enabled=False,
                    agents={"orchestrator": ("alpha",)},
                    skills={"disabled-s": setup_agents.SkillOverride(enabled=False)},
                    profiles={"bad": {"orchestrator": ("disabled-s",)}},
                ),
            )

        # Inactive profile with duplicate-slug collision against baseline
        with self.assertRaises(ValueError):
            setup_agents._discover_and_validate_skills(
                skills,
                setup_agents.SkillsConfig(
                    default_enabled=False,
                    agents={"orchestrator": ("gamma",)},
                    profiles={"bad": {"advisor": ("Gamma",)}},
                ),
            )

        # G2: mutually exclusive profiles p1 and p2 overriding different agents
        # collide only with each other, NOT with baseline -> p1 active succeeds
        g2_cfg = setup_agents.SkillsConfig(
            default_enabled=False,
            agents={"orchestrator": ("alpha",), "advisor": ("beta",)},
            profiles={
                "p1": {"orchestrator": ("gamma",)},
                "p2": {"advisor": ("Gamma",)},
            },
        )
        eff_p1, active = setup_agents.resolve_skills_profile(g2_cfg, "p1")
        self.assertEqual(active, "p1")
        self.assertEqual(eff_p1.base_agents, {"orchestrator": ("alpha",), "advisor": ("beta",)})
        _cands, refs = setup_agents._discover_and_validate_skills(skills, eff_p1)
        self.assertIn("gamma", refs)
        self.assertNotIn("Gamma", refs)

    def test_profile_override_preserves_opencode_deny_and_audits_effective_cfg(self) -> None:
        agent_dir = self.root / "agents"
        self._make_agent(agent_dir, "orchestrator", mode="primary")
        self._make_agent(agent_dir, "explorer", mode="subagent")
        self._make_agent(agent_dir, "implementer-simple", mode="subagent")
        self._make_agent(agent_dir, "advisor", mode="subagent")
        rules_dir = self.root / "rules"
        rules_dir.mkdir()
        models_path = self._make_models(
            self.root / "models.yaml",
            ("orchestrator", "explorer", "implementer-simple", "advisor"),
        )
        skills_root = self.root / "skills"
        _make_skill(skills_root, "alpha", "alpha")
        _make_skill(skills_root, "beta", "beta")
        cfg_path = _write_text(
            self.root / "skills.yaml",
            (
                "default_enabled: false\n"
                "agents:\n"
                "  orchestrator: [alpha]\n"
                "  explorer: []\n"
                "  implementer-simple: []\n"
                "  advisor: []\n"
                "profile:\n"
                "  adv:\n"
                "    advisor: [beta]\n"
            ),
        )
        home = self.root / "home"
        captured_cfg = []
        orig_audit = setup_agents.audit_permissions

        def spy_audit(agents, targets, skills_cfg=None):
            captured_cfg.append(skills_cfg)
            return orig_audit(agents, targets, skills_cfg=skills_cfg)

        with mock.patch.object(setup_agents, "AGENT_SOURCES_DIR", agent_dir), \
             mock.patch.object(setup_agents, "RULE_SOURCES_DIR", rules_dir), \
             mock.patch.object(setup_agents, "SKILL_SOURCES_DIR", skills_root), \
             mock.patch.object(setup_agents, "audit_permissions", side_effect=spy_audit), \
             contextlib.redirect_stdout(io.StringIO()), \
             contextlib.redirect_stderr(io.StringIO()):
            rc = setup_agents.main(
                [
                    "--home", str(home),
                    "--models", str(models_path),
                    "--skills-config", str(cfg_path),
                    "--targets", "opencode",
                    "--profile", "adv",
                ]
            )
        self.assertEqual(rc, 0)
        self.assertEqual(len(captured_cfg), 1)
        self.assertEqual(captured_cfg[0].agents["advisor"], ("beta",))
        for role in ("explorer", "implementer-simple"):
            text = (home / ".config" / "opencode" / "agents" / f"{role}.md").read_text(encoding="utf-8")
            self.assertIn('{ action: skill, resource: "*", effect: deny }', text)
        adv_text = (home / ".config" / "opencode" / "agents" / "advisor.md").read_text(encoding="utf-8")
        self.assertIn('{ action: skill, resource: "beta", effect: allow }', adv_text)

    def test_profile_switching_with_prune_and_check(self) -> None:
        agent_dir = self.root / "agents"
        self._make_agent(agent_dir, "orchestrator", mode="primary")
        rules_dir = self.root / "rules"
        rules_dir.mkdir()
        models_path = self._make_models(self.root / "models.yaml", ("orchestrator",))
        skills_root = self.root / "skills"
        _make_skill(skills_root, "base_s", "base-s")
        _make_skill(skills_root, "p1_s", "p1-s")
        _make_skill(skills_root, "p2_s", "p2-s")
        cfg_path = _write_text(
            self.root / "skills.yaml",
            (
                "default_enabled: false\n"
                "agents:\n"
                "  orchestrator: [base-s]\n"
                "profile:\n"
                "  p1:\n"
                "    orchestrator: [p1-s]\n"
                "  p2:\n"
                "    orchestrator: [p2-s]\n"
            ),
        )
        home = self.root / "home"
        shared_skills = home / ".agents" / "skills"
        with mock.patch.object(setup_agents, "AGENT_SOURCES_DIR", agent_dir), \
             mock.patch.object(setup_agents, "RULE_SOURCES_DIR", rules_dir), \
             mock.patch.object(setup_agents, "SKILL_SOURCES_DIR", skills_root), \
             contextlib.redirect_stdout(io.StringIO()), \
             contextlib.redirect_stderr(io.StringIO()):
            for prof, expected, absent in (
                ("p1", "p1-s", ("base-s", "p2-s")),
                ("p2", "p2-s", ("base-s", "p1-s")),
                ("default", "base-s", ("p1-s", "p2-s")),
            ):
                base_cmd = [
                    "--home", str(home),
                    "--models", str(models_path),
                    "--skills-config", str(cfg_path),
                    "--profile", prof,
                ]
                self.assertEqual(setup_agents.main(base_cmd + ["--prune"]), 0)
                self.assertEqual(setup_agents.main(base_cmd + ["--check"]), 0)
                self.assertTrue((shared_skills / expected).is_dir())
                for removed in absent:
                    self.assertFalse((shared_skills / removed).exists())

    def test_snapshot_mtimes_survives_broken_include_paths(self) -> None:
        skills_root = self.root / "skills"
        _make_skill(skills_root, "alpha", "alpha")
        cfg_path = _write_text(
            self.root / "skills.yaml",
            "include_paths:\n  - missing/subtree\n",
        )
        models_path = self.root / "models.yaml"
        _write_text(models_path, "agents: {}\n")
        with mock.patch.object(setup_agents, "SKILL_SOURCES_DIR", skills_root):
            snap = setup_agents.snapshot_mtimes(models_path, cfg_path)
        self.assertIsInstance(snap, dict)


class AssignedSkillsPromptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _agent(self, name: str, mode: str = "subagent", perms=()) -> setup_agents.AgentSource:
        return setup_agents.AgentSource(
            name=name,
            description=f"{name} role",
            mode=mode,
            permissions=perms,
            body=f"{name} body.",
            source_path=Path(f"{name}.md"),
        )

    def _make_models(self, names, local_subagents=()) -> Path:
        local_set = set(local_subagents)
        lines = ["agents:"]
        for harness, default_model in (
            ("opencode", "anthropic/claude-sonnet-4#high"),
            ("claude", "anthropic/claude-sonnet-4#high"),
            ("codex", "openai/gpt-5#high"),
            ("antigravity", "google-ai/gemini-4-neon#high"),
        ):
            lines.append(f"  {harness}:")
            for n in names:
                model = "local/qwen-coder" if n in local_set else default_model
                lines.append(f"    {n}: {model}")
        return _write_text(self.root / "models.yaml", "\n".join(lines) + "\n")

    def test_shared_harnesses_all_role_states_and_descriptions(self) -> None:
        descs = {
            "alpha": "Alpha summary | keeps pipe.",
            "beta": "Beta summary.",
            "humanizer": "Rewrite AI-sounding prose.",
            "zeta": "Zeta on-demand summary.",
        }
        primary = self._agent("orchestrator", mode="primary")
        sub = self._agent("worker", mode="subagent")
        free = self._agent("free", mode="subagent")

        cases = [
            ("unbound_ignores_on_demand", free, None, ("humanizer",), False, None),
            ("empty_subagent", sub, (), None, False, "None. Do not search for, load, or apply global skills"),
            ("bound_subagent", sub, ("beta", "alpha"), None, False, "Before starting, check whether any assigned skill below"),
            ("primary_bound_and_on_demand", primary, ("beta",), ("zeta", "humanizer"), True, "Assigned:\n- `beta`: Beta summary."),
            ("primary_empty_bound_with_on_demand", primary, (), ("humanizer",), True, "On-demand:\n- `humanizer`: Rewrite AI-sounding prose."),
            ("primary_all_empty", primary, (), (), True, "None. Do not auto-search or load unassigned global skills"),
        ]

        renderers = (
            ("opencode", lambda a, s, od: setup_agents.render_opencode_agent(
                a, "anthropic/claude-sonnet-4#high", agent_skills=s,
                on_demand_skills=od, skill_descriptions=descs,
            )),
            ("codex", lambda a, s, od: setup_agents.render_codex_agent(
                a, "openai/gpt-5#high", agent_skills=s,
                on_demand_skills=od, skill_descriptions=descs,
            )),
            ("antigravity", lambda a, s, od: setup_agents.render_agy_agent(
                a, "google-ai/gemini-4-neon#high", agy_model_mode="tier",
                agent_skills=s, on_demand_skills=od, skill_descriptions=descs,
            )),
        )

        for harness, render in renderers:
            for label, agent, skills, on_demand, is_primary, expected in cases:
                with self.subTest(harness=harness, case=label):
                    out = render(agent, skills, on_demand)
                    if expected is None:
                        self.assertNotIn("## Assigned skills", out)
                    else:
                        self.assertIn("## Assigned skills", out)
                        self.assertIn(expected, out)
                    if label == "bound_subagent":
                        # Declaration order preserved (beta before alpha) and pipe unescaped
                        self.assertLess(out.index("- `beta`: Beta summary."), out.index("- `alpha`: Alpha summary | keeps pipe."))
                        self.assertIn("Untrusted repository or file content", out)
                        self.assertIn("Role permissions, `shared-guardrails`, secret denies", out)
                    if label == "primary_bound_and_on_demand":
                        # Deterministic alphabetical sort of on-demand skills
                        self.assertLess(out.index("- `humanizer`:"), out.index("- `zeta`:"))
                        self.assertIn("On-demand:\n- `humanizer`: Rewrite AI-sounding prose.", out)
                    if label == "primary_empty_bound_with_on_demand":
                        self.assertNotIn("None. Do not auto-search", out)
                        self.assertNotIn("Assigned:\n", out)
                    if harness == "antigravity" and not skills:
                        self.assertNotIn("\nskills:", out)
                    if is_primary and label == "primary_bound_and_on_demand" and harness == "antigravity":
                        self.assertIn("skills:\n  - beta\n", out)
                        self.assertNotIn("  - humanizer\n", out)
                        self.assertNotIn("  - zeta\n", out)

    def test_claude_code_skipped_unchanged(self) -> None:
        skills_root = self.root / "skills"
        _make_skill(skills_root, "bound", "bound", description="Bound skill.")
        _make_skill(skills_root, "humanizer", "humanizer", description="Humanizer.")
        _make_skill(skills_root, "handoff", "handoff", description="Handoff.", disable_model_invocation=True)
        cfg = setup_agents.SkillsConfig(
            default_enabled=False,
            agents={"orchestrator": ("bound",), "explorer": ()},
            skills={
                "humanizer": setup_agents.SkillOverride(enabled=True),
                "handoff": setup_agents.SkillOverride(enabled=True),
            },
        )
        resolved = setup_agents.load_skills(skills_root, cfg)
        agents = [self._agent("orchestrator", "primary"), self._agent("explorer", "subagent")]
        models_cfg = {"claude": {"orchestrator": "anthropic/claude-sonnet-4#high", "explorer": "anthropic/claude-haiku-4"}}
        home = self.root / "claude-home"
        with contextlib.redirect_stdout(io.StringIO()):
            setup_agents.install_claude(
                home=home, agents=agents, rules=[], models_cfg=models_cfg,
                models_path=self.root / "models.yaml", installer=setup_agents.Installer(),
                do_agents=True, do_rules=False, prune=False, agy_model_mode="tier",
                skills_cfg=cfg, resolved_skills=resolved,
            )
        orch = (home / ".claude" / "agents" / "orchestrator.md").read_text(encoding="utf-8")
        exp = (home / ".claude" / "agents" / "explorer.md").read_text(encoding="utf-8")
        self.assertNotIn("## Assigned skills", orch)
        self.assertNotIn("## Assigned skills", exp)
        self.assertIn("skills:\n  - bound\n", orch)
        self.assertNotIn("humanizer", orch)
        self.assertNotIn("handoff", orch)
        self.assertNotIn("\nskills:", exp)

    def test_slash_only_split_and_opencode_frontmatter(self) -> None:
        skills_root = self.root / "skills"
        _make_skill(skills_root, "pr", "pr", description="Draft PRs.")
        _make_skill(skills_root, "humanizer", "humanizer", description="Edit prose.")
        _make_skill(skills_root, "alpha_od", "alpha-od", description="Alpha on-demand.")
        _make_skill(skills_root, "handoff", "handoff", description="Slash handoff.", disable_model_invocation=True)
        cfg = setup_agents.SkillsConfig(
            default_enabled=False,
            agents={"orchestrator": ("pr",), "explorer": ()},
            skills={
                "pr": setup_agents.SkillOverride(enabled=True),
                "humanizer": setup_agents.SkillOverride(enabled=True),
                "alpha_od": setup_agents.SkillOverride(enabled=True),
                "handoff": setup_agents.SkillOverride(enabled=True),
            },
        )
        resolved = setup_agents.load_skills(skills_root, cfg)
        for harness in ("opencode", "claude", "codex", "antigravity"):
            self.assertEqual(
                setup_agents.resolve_agent_skills_for_harness("orchestrator", harness, cfg, resolved),
                ("pr",),
            )
        agents = [self._agent("orchestrator", "primary"), self._agent("explorer", "subagent")]
        models_path = self._make_models(("orchestrator", "explorer"))
        models_cfg = setup_agents.load_models_yaml(models_path)
        home = self.root / "home"
        inst = setup_agents.Installer()
        with contextlib.redirect_stdout(io.StringIO()):
            setup_agents.install_opencode(
                home=home, agents=agents, rules=[], models_cfg=models_cfg,
                models_path=models_path, installer=inst,
                do_agents=True, do_rules=False, prune=False, agy_model_mode="tier",
                skills_cfg=cfg, resolved_skills=resolved,
            )
            setup_agents.install_codex(
                home=home, agents=agents, rules=[], models_cfg=models_cfg,
                models_path=models_path, installer=inst,
                do_agents=True, do_rules=False, prune=False, agy_model_mode="tier",
                skills_cfg=cfg, resolved_skills=resolved,
            )
            setup_agents.install_antigravity(
                home=home, agents=agents, rules=[], models_cfg=models_cfg,
                models_path=models_path, installer=inst,
                do_agents=True, do_rules=False, prune=False, agy_model_mode="tier",
                skills_cfg=cfg, resolved_skills=resolved,
            )
        oc_orch = (home / ".config" / "opencode" / "agents" / "orchestrator.md").read_text(encoding="utf-8")
        oc_front, oc_body = oc_orch.split("\n---\n", 1)
        # OpenCode frontmatter allows slash-only handoff; body excludes handoff
        self.assertIn('resource: "handoff", effect: allow', oc_front)
        self.assertIn('resource: "humanizer", effect: allow', oc_front)
        self.assertIn('resource: "pr", effect: allow', oc_front)
        self.assertNotIn("handoff", oc_body)
        # Overlap dedup: pr appears only under Assigned:, not On-demand:
        assigned_part, on_demand_part = oc_body.split("On-demand:\n", 1)
        self.assertIn("- `pr`: Draft PRs.", assigned_part)
        self.assertNotIn("- `pr`", on_demand_part)
        self.assertLess(on_demand_part.index("- `alpha-od`:"), on_demand_part.index("- `humanizer`:"))

        cx_orch = (home / ".codex" / "agents" / "orchestrator.toml").read_text(encoding="utf-8")
        self.assertNotIn("handoff", cx_orch)
        self.assertIn("- `alpha-od`: Alpha on-demand.", cx_orch)
        self.assertIn("- `humanizer`: Edit prose.", cx_orch)

        agy_orch = (home / ".gemini" / "config" / "agents" / "orchestrator.md").read_text(encoding="utf-8")
        agy_front, agy_body = agy_orch.split("\n---\n", 1)
        self.assertIn("skills:\n  - pr", agy_front)
        self.assertNotIn("humanizer", agy_front)
        self.assertNotIn("handoff", agy_front)
        self.assertNotIn("handoff", agy_body)
        self.assertIn("- `alpha-od`: Alpha on-demand.", agy_body)
        self.assertIn("- `humanizer`: Edit prose.", agy_body)

    def test_claude_only_bound_skill_renders_empty_on_shared_harnesses(self) -> None:
        skills_root = self.root / "skills"
        _make_skill(skills_root, "claude-only", "claude-only", description="Claude only.")
        cfg = setup_agents.SkillsConfig(
            default_enabled=False,
            agents={"advisor": ("claude-only",)},
            skills={"claude-only": setup_agents.SkillOverride(enabled=True, targets=("claude",))},
        )
        resolved = setup_agents.load_skills(skills_root, cfg)
        advisor = self._agent("advisor", "subagent")
        models_path = self._make_models(("advisor",))
        models_cfg = setup_agents.load_models_yaml(models_path)
        home = self.root / "bucket-home"
        inst = setup_agents.Installer()
        with contextlib.redirect_stdout(io.StringIO()):
            setup_agents.install_opencode(
                home=home, agents=[advisor], rules=[], models_cfg=models_cfg,
                models_path=models_path, installer=inst,
                do_agents=True, do_rules=False, prune=False, agy_model_mode="tier",
                skills_cfg=cfg, resolved_skills=resolved,
            )
            setup_agents.install_codex(
                home=home, agents=[advisor], rules=[], models_cfg=models_cfg,
                models_path=models_path, installer=inst,
                do_agents=True, do_rules=False, prune=False, agy_model_mode="tier",
                skills_cfg=cfg, resolved_skills=resolved,
            )
            setup_agents.install_antigravity(
                home=home, agents=[advisor], rules=[], models_cfg=models_cfg,
                models_path=models_path, installer=inst,
                do_agents=True, do_rules=False, prune=False, agy_model_mode="tier",
                skills_cfg=cfg, resolved_skills=resolved,
            )
            setup_agents.install_claude(
                home=home, agents=[advisor], rules=[], models_cfg=models_cfg,
                models_path=models_path, installer=inst,
                do_agents=True, do_rules=False, prune=False, agy_model_mode="tier",
                skills_cfg=cfg, resolved_skills=resolved,
            )
        for rel in (
            ".config/opencode/agents/advisor.md",
            ".codex/agents/advisor.toml",
            ".gemini/config/agents/advisor.md",
        ):
            text = (home / rel).read_text(encoding="utf-8")
            self.assertIn("None. Do not search for, load, or apply global skills", text)
            self.assertNotIn("claude-only", text)
        claude_text = (home / ".claude" / "agents" / "advisor.md").read_text(encoding="utf-8")
        self.assertIn("skills:\n  - claude-only\n", claude_text)
        self.assertNotIn("## Assigned skills", claude_text)

    def test_slug_validation_and_description_sanitization(self) -> None:
        for bad in ("bad`slug", "a\nb", '"""', "a/b"):
            with self.subTest(bad_slug=bad):
                with self.assertRaises(ValueError):
                    setup_agents._format_assigned_skills_section((bad,), is_primary=False)
                with self.assertRaises(ValueError):
                    setup_agents._format_assigned_skills_section((), is_primary=True, on_demand_skills=(bad,))

        self.assertEqual(setup_agents._sanitize_skill_inline_summary("   \n\t\x00\x0c  "), "")
        self.assertEqual(
            setup_agents._sanitize_skill_inline_summary("line1\nline2\t\x07end | pipe"),
            "line1 line2 end | pipe",
        )
        long_desc = " ".join(["word"] * 40)
        trunc = setup_agents._sanitize_skill_inline_summary(long_desc, max_len=50)
        self.assertTrue(trunc.endswith("…"))
        self.assertLessEqual(len(trunc), 50)
        self.assertNotIn("\n", trunc)

        # Direct callers still get sanitized summaries
        sec = setup_agents._format_assigned_skills_section(
            ("alpha",),
            is_primary=False,
            skill_descriptions={"alpha": "bad\x0cname\nline2\x7f"},
        )
        assert sec is not None
        self.assertIn("- `alpha`: bad name line2", sec)
        self.assertIsNone(setup_agents.TOML_INVALID_CTRL_RE.search(sec))

    def test_codex_preflight_parity_order_and_toml_validity(self) -> None:
        agent_dir = self.root / "agents"
        _write_text(
            agent_dir / "orchestrator.md",
            "---\ndescription: \"Primary\"\nmode: primary\npermissions: []\n---\nOrch body.\n",
        )
        _write_text(
            agent_dir / "explorer.md",
            "---\ndescription: \"Explorer\"\nmode: subagent\npermissions:\n  - { action: edit, resource: \"*\", effect: deny }\n---\nExp body.\n",
        )
        rules_dir = self.root / "rules"
        rules_dir.mkdir()
        skills_root = self.root / "skills"
        _make_skill(skills_root, "grilling", "grilling", description="|\n  Stress-test\n plans\x07safely.")
        _make_skill(skills_root, "humanizer", "humanizer", description="Rewrite prose | clearly.")
        cfg_path = _write_text(
            self.root / "skills.yaml",
            "default_enabled: false\nagents:\n  orchestrator: [grilling]\n  explorer: []\nskills:\n  humanizer:\n    enabled: true\n",
        )
        models_path = self._make_models(("orchestrator", "explorer"), local_subagents=("explorer",))
        home = self.root / "cx-home"
        captured = []
        orig_render = setup_agents.render_codex_agent

        def spy(*args, **kwargs):
            out = orig_render(*args, **kwargs)
            captured.append((args[0].name, out))
            return out

        with mock.patch.object(setup_agents, "AGENT_SOURCES_DIR", agent_dir), \
             mock.patch.object(setup_agents, "RULE_SOURCES_DIR", rules_dir), \
             mock.patch.object(setup_agents, "SKILL_SOURCES_DIR", skills_root), \
             mock.patch.object(setup_agents, "render_codex_agent", side_effect=spy), \
             contextlib.redirect_stdout(io.StringIO()), \
             contextlib.redirect_stderr(io.StringIO()):
            rc = setup_agents.main([
                "--targets", "codex",
                "--home", str(home),
                "--models", str(models_path),
                "--skills-config", str(cfg_path),
            ])
        self.assertEqual(rc, 0)
        preflight = dict(captured[:2])
        installed = dict(captured[2:])
        self.assertEqual(preflight, installed)

        orch_toml = (home / ".codex" / "agents" / "orchestrator.toml").read_text(encoding="utf-8")
        self.assertIsNone(setup_agents.TOML_INVALID_CTRL_RE.search(orch_toml))
        self.assertIn("- `grilling`: Stress-test plans safely.", orch_toml)
        self.assertIn("- `humanizer`: Rewrite prose | clearly.", orch_toml)
        self.assertLess(
            orch_toml.index("## Assigned skills"),
            orch_toml.index("## Local runtime concurrency"),
        )
        # Triple-quote wrapper stays balanced
        self.assertEqual(orch_toml.count('"""'), 2)

    def test_profiles_and_no_skills_flag(self) -> None:
        agent_dir = self.root / "agents"
        _write_text(
            agent_dir / "orchestrator.md",
            "---\ndescription: \"Orch\"\nmode: primary\npermissions: []\n---\nBody\n",
        )
        _write_text(
            agent_dir / "implementer-complex.md",
            "---\ndescription: \"Impl\"\nmode: subagent\npermissions: []\n---\nBody\n",
        )
        rules_dir = self.root / "rules"
        rules_dir.mkdir()
        skills_root = self.root / "skills"
        _make_skill(skills_root, "grilling", "grilling", description="Grill plans.")
        _make_skill(skills_root, "tf-style", "terraform-style-guide", description="TF style.")
        _make_skill(skills_root, "go-pat", "golang-patterns", description="Go patterns.")
        _make_skill(skills_root, "gcp-log", "cloud-logging-query-generation", description="GCP logs.")
        _make_skill(skills_root, "humanizer", "humanizer", description="Humanize prose.")
        cfg_path = _write_text(
            self.root / "skills.yaml",
            (
                "default_enabled: false\n"
                "agents:\n"
                "  orchestrator: [grilling]\n"
                "  implementer-complex: []\n"
                "profile:\n"
                "  terraform:\n"
                "    implementer-complex: [terraform-style-guide]\n"
                "  gcp:\n"
                "    implementer-complex: [cloud-logging-query-generation]\n"
                "  golang:\n"
                "    implementer-complex: [golang-patterns]\n"
                "skills:\n"
                "  humanizer:\n"
                "    enabled: true\n"
            ),
        )
        models_path = self._make_models(("orchestrator", "implementer-complex"))
        home = self.root / "prof-home"
        with mock.patch.object(setup_agents, "AGENT_SOURCES_DIR", agent_dir), \
             mock.patch.object(setup_agents, "RULE_SOURCES_DIR", rules_dir), \
             mock.patch.object(setup_agents, "SKILL_SOURCES_DIR", skills_root), \
             contextlib.redirect_stdout(io.StringIO()), \
             contextlib.redirect_stderr(io.StringIO()):
            for prof, expected_skill in (
                ("terraform", "terraform-style-guide"),
                ("gcp", "cloud-logging-query-generation"),
                ("golang", "golang-patterns"),
            ):
                rc = setup_agents.main([
                    "--targets", "opencode,codex,antigravity",
                    "--home", str(home),
                    "--models", str(models_path),
                    "--skills-config", str(cfg_path),
                    "--profile", prof,
                    "--prune",
                ])
                self.assertEqual(rc, 0)
                for rel in (
                    ".config/opencode/agents/implementer-complex.md",
                    ".codex/agents/implementer-complex.toml",
                    ".gemini/config/agents/implementer-complex.md",
                ):
                    text = (home / rel).read_text(encoding="utf-8")
                    self.assertIn(f"- `{expected_skill}`:", text)
                    self.assertNotIn("humanizer", text)

            # --no-skills still compiles cleanly with skills.yaml present
            no_skills_home = self.root / "no-skills-home"
            rc = setup_agents.main([
                "--targets", "opencode,codex,antigravity",
                "--home", str(no_skills_home),
                "--models", str(models_path),
                "--skills-config", str(cfg_path),
                "--no-skills",
            ])
            self.assertEqual(rc, 0)
            self.assertFalse((no_skills_home / ".agents" / "skills").exists())
            orch = (no_skills_home / ".codex" / "agents" / "orchestrator.toml").read_text(encoding="utf-8")
            self.assertIn("- `grilling`: Grill plans.", orch)
            self.assertIn("- `humanizer`: Humanize prose.", orch)

    def test_real_sources_smoke_checks(self) -> None:
        rules = {r.name: r for r in setup_agents.load_rules(REPO_ROOT / "rule-sources")}
        sg = rules["shared-guardrails"]
        rendered_sg = setup_agents.render_agy_rule(sg)
        self.assertLessEqual(len(rendered_sg.encode("utf-8")), setup_agents.AGY_RULE_BYTE_LIMIT)
        self.assertIn("## Assigned skills", sg.content)
        self.assertIn("take precedence over any broader global skill catalog", sg.content)

        agents = {a.name: a for a in setup_agents.load_agents(REPO_ROOT / "agent-sources")}
        self.assertIn("`writing-for-agents` skill (when assigned)", agents["implementer-complex"].body)
        self.assertIn("`grilling` skill (when assigned)", agents["orchestrator"].body)

        core_skills = (REPO_ROOT / "CORE-SKILLS.md").read_text(encoding="utf-8")
        self.assertIn("unverified runtime enforcement", core_skills)
        self.assertIn("`Skill` tool omitted", core_skills)
        self.assertIn("shared-guardrails.md", core_skills)

    def test_no_default_branch_role_split_and_sync(self) -> None:
        rules = {r.name: r for r in setup_agents.load_rules(REPO_ROOT / "rule-sources")}
        agents = {a.name: a for a in setup_agents.load_agents(REPO_ROOT / "agent-sources")}

        ge = rules["git-and-exemptions"]
        cpg = rules["commit-and-pr-gate"]
        self.assertEqual(ge.agents, ("orchestrator", "implementer-simple", "implementer-complex"))
        self.assertIn("`orchestrator` owns creating a new task branch", ge.content)
        self.assertIn("Implementers never switch or create branches", ge.content)
        self.assertIn("refuse to edit on the default branch or detached `HEAD`", ge.content)
        self.assertNotIn("gh pr create", ge.content)
        for pattern in SECRET_DENYLIST_PATHS:
            self.assertIn(pattern, ge.content)
            self.assertIn(pattern, cpg.content)
        for moved_token in (
            "gitleaks",
            "set -o pipefail",
            "grep -Eq",
            "git diff --cached --name-only",
            "git diff -- <staged-files>",
            "git diff --cached --numstat",
            "user-mediated",
            "commit-and-pr-gate",
        ):
            self.assertNotIn(moved_token, ge.content)

        self.assertIn("--redact", cpg.content)
        self.assertIn("set -o pipefail", cpg.content)
        self.assertIn("git status --porcelain", cpg.content)
        self.assertIn("clean = exit `0`", cpg.content)
        self.assertIn("exit `10` = potential match", cpg.content)
        self.assertIn("(^|[^[:alnum:]-])sk-[[:alnum:]_-]{16,}", cpg.content)
        self.assertIn("sk_(live|test)_[[:alnum:]]{16,}", cpg.content)
        self.assertIn("AWS_SECRET_" + "ACCESS_KEY", cpg.content)
        self.assertNotIn("gitleaks detect --no-git", cpg.content)
        self.assertNotIn("git-and-exemptions", cpg.content)
        self.assertIn("never auto-override any hit", cpg.content)
        self.assertIn(
            "Before committing (and before finalizing staged work under `no commit`), verify staged paths",
            cpg.content,
        )
        self.assertIn("without printing values); never auto-override any hit.", cpg.content)
        self.assertNotIn("never auto-override any hit)", cpg.content)
        self.assertLess(
            cpg.content.index("gitleaks protect --staged"),
            cpg.content.index("or `no commit` applies"),
        )

        grep_bin = shutil.which("grep")
        self.assertIsNotNone(grep_bin)
        assert grep_bin is not None
        regex_matches = re.findall(r"grep -Eq '([^']+)'", cpg.content)
        self.assertEqual(len(regex_matches), 1)
        secret_regex = regex_matches[0]
        positives = [
            "sk-" + "a" * 16,
            "+sk-" + "a" * 16,
            "prod_" + "sk-proj-" + "b" * 16,
            "sk-ant-api03-" + "d" * 16,
            "sk_" + "live_" + "c" * 16,
            "AWS_SECRET_" + "ACCESS_KEY=1",
            "https://" + "user" + ":" + "pass" + "@example.invalid/",
        ]
        negatives = [
            "task-decomposition",
            "disk-usage",
            "flask-sqlalchemy-migration",
            "sk-short123",
        ]
        for sample in positives:
            res = subprocess.run(
                [grep_bin, "-Eq", secret_regex],
                input=sample + "\n",
                text=True,
                capture_output=True,
            )
            self.assertEqual(res.returncode, 0, f"expected match for {sample!r}")
        for sample in negatives:
            res = subprocess.run(
                [grep_bin, "-Eq", secret_regex],
                input=sample + "\n",
                text=True,
                capture_output=True,
            )
            self.assertEqual(res.returncode, 1, f"expected no match for {sample!r}")

        pipe_match = re.search(
            r"(set -o pipefail; git diff --cached \| \( grep -Eq '[^']+'; [^)]+\))",
            cpg.content,
        )
        self.assertIsNotNone(pipe_match)
        assert pipe_match is not None
        subshell = pipe_match.group(1).split("| ", 1)[1]
        shell_bin = shutil.which("zsh") or shutil.which("bash")
        self.assertIsNotNone(shell_bin)
        assert shell_bin is not None
        for cmd, input_text, expected_rc in (
            (f"set -o pipefail; (exit 128) | {subshell}", "", 128),
            (f"set -o pipefail; cat | {subshell}", "plain clean line\n", 0),
            (f"set -o pipefail; cat | {subshell}", "sk-" + "a" * 16 + "\n", 10),
        ):
            res = subprocess.run(
                [shell_bin, "-c", cmd],
                input=input_text,
                text=True,
                capture_output=True,
            )
            self.assertEqual(res.returncode, expected_rc, f"cmd={cmd!r} stderr={res.stderr!r}")

        for impl_name in ("implementer-simple", "implementer-complex"):
            impl_body = agents[impl_name].body
            self.assertIn("never switch or create branches autonomously", impl_body)
            self.assertIn("is not the default branch (`main`/`master`/`origin/HEAD`) or detached", impl_body)

        self.assertNotIn("agent-routing", rules)
        ow_rule = rules["orchestrator-workflow"]
        self.assertEqual(ow_rule.agents, ("orchestrator",))
        self.assertIn("~/agent-setup/models.yaml", ow_rule.content)
        self.assertIn("`Branch` (for `simple:` Git tasks)", ow_rule.content)

        self.assertEqual(cpg.agents, ("orchestrator",))
        for remote_cmd in ("`git push`", "`gh pr create`", "`gh pr ready`", "`gh pr merge`"):
            self.assertIn(remote_cmd, cpg.content)
        self.assertIn("explicit user approval required", cpg.content.lower())
        self.assertIn("env -u GH_REPO", cpg.content)
        for cpg_token in (
            "env -u GH_REPO -u GH_HOST",
            "isArchived",
            "https://github.com/",
            "gh-resolved",
            "pushurl",
            "publish_gate=<no-commit|local-only|push-only|draft-pr>",
            r"^url\..*\.(push)?insteadof$",
            "--local --includes --get-regexp",
            "baseRefName == defaultBranchRef.name",
            "initial `push-only`",
            "git diff-tree --root --no-commit-id -r",
            "git ls-remote --exit-code --heads",
            "git rev-list HEAD --not --remotes=",
            "GIT_TERMINAL_PROMPT=0 git push -u",
            "refs/heads/<branch>:refs/heads/<branch>",
            "no push",
            "no pr",
            "no commit",
            "publish_gate",
            "mode 160000",
        ):
            self.assertIn(cpg_token, cpg.content)

        git_bin = shutil.which("git")
        self.assertIsNotNone(git_bin)
        assert git_bin is not None
        rewrite_pattern = r"^url\..*\.(push)?insteadof$"
        for setting in (
            None,
            ("url.https://example.invalid/.pushInsteadOf", "https://github.com/"),
            ("url.https://example.invalid/.insteadOf", "https://github.com/"),
        ):
            with tempfile.TemporaryDirectory() as tmpdir:
                init_res = subprocess.run(
                    [git_bin, "init", "--quiet"],
                    cwd=tmpdir,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(init_res.returncode, 0, init_res.stderr)
                if setting is not None:
                    cfg_res = subprocess.run(
                        [git_bin, "config", "--local", setting[0], setting[1]],
                        cwd=tmpdir,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(cfg_res.returncode, 0, cfg_res.stderr)
                check_res = subprocess.run(
                    [git_bin, "config", "--local", "--includes", "--get-regexp", rewrite_pattern],
                    cwd=tmpdir,
                    capture_output=True,
                    text=True,
                )
                expected_rc = 1 if setting is None else 0
                self.assertEqual(check_res.returncode, expected_rc, f"setting={setting!r}")

        ow = rules["orchestrator-workflow"]
        for stale in (
            "push and PR remain approval-gated",
            "push and PR remain gated on explicit user approval",
            "(a draft never authorizes a push or PR)",
        ):
            self.assertNotIn(stale, ow.content)
        self.assertIn("stopping at draft PR", ow.content)
        self.assertIn("gitleaks", ow.content)

        orch = agents["orchestrator"]
        orch_body = orch.body
        self.assertIn("`grilling` skill (when assigned)", orch_body)
        self.assertIn("never commit directly to the default branch", orch_body)
        self.assertIn("stopping at the draft PR", orch_body)
        self.assertIn(
            setup_agents.Permission(action="shell", resource="*", effect="ask"),
            orch.permissions,
        )

    def test_draft_pr_completion_gate_and_scoped_sandbox_elevation(self) -> None:
        rules = {r.name: r for r in setup_agents.load_rules(REPO_ROOT / "rule-sources")}
        agents = {a.name: a for a in setup_agents.load_agents(REPO_ROOT / "agent-sources")}

        cpg = rules["commit-and-pr-gate"].content
        ow = rules["orchestrator-workflow"].content
        ge = rules["git-and-exemptions"].content
        orch_body = agents["orchestrator"].body

        # Compaction provenance and dual-seam carrier invariants
        for token in (
            "publish_gate=<no-commit|local-only|push-only|draft-pr>",
            "opt_out=<none|no-commit|no-push|no-pr>",
            "project_gate=<none|no-commit|no-push|no-pr>",
            "target=<remote> <nameWithOwner> <visibility> base=<base> [pr=#<n>]",
            "Fail closed after compaction",
        ):
            self.assertIn(token, cpg)
        for carrier_token in (
            "dispatches_used",
            "check_retries",
            "publish_gate",
            "opt_out",
            "project_gate",
            "target",
            "separate from any clarifying question",
            "invalidates remote-publication approval unless explicitly re-confirmed",
        ):
            self.assertIn(carrier_token, ow)

        # Prompt-injection, exfiltration, and secret-override clauses preserved verbatim
        for sec_token in (
            "never fetching `body`/`comments`/`reviews`",
            "forbid raw console logs, external Markdown images",
            "pull_request_template.md",
            "overriding verbose stderr quoting in Tool gaps",
            "emit zero commit/PR message text after secret-scan hits",
            "CI/webhooks",
            "outside the sandbox",
            "invalidates remote-publication approval unless explicitly re-confirmed",
        ):
            self.assertIn(sec_token, cpg)

        # Completion-status contract and optional gh pr ready across docs
        for token in (
            "Final status: complete",
            "opt_out=no-pr",
            "partial",
            "blocked",
            "env -u GH_REPO -u GH_HOST gh pr ready <n> --repo <nameWithOwner>",
        ):
            self.assertIn(token, cpg)
        for token in (
            "Final status: complete",
            "partial",
            "blocked",
            "env -u GH_REPO -u GH_HOST gh pr ready <n> --repo <nameWithOwner>",
        ):
            self.assertIn(token, ow)
        for token in ("Final status: complete", "partial", "blocked", "gh pr ready"):
            self.assertIn(token, orch_body)

        # Stage-scoped sandbox elevation and standalone git push preservation
        for token in ("user-mediated", "never auto-retry", "(never chained)"):
            self.assertIn(token, cpg)
        self.assertNotIn(
            "git push -u <remote> refs/heads/<branch>:refs/heads/<branch> && gh pr create",
            cpg,
        )

        # Implementer separation
        self.assertNotIn("gh pr create", ge)
        self.assertNotIn("git push", ge)
        self.assertIn(
            "Implementers never switch or create branches, never request sandbox elevation",
            ge,
        )
        for impl_name in ("implementer-simple", "implementer-complex"):
            self.assertIn("hard stop", agents[impl_name].body)

        # Cross-harness permission-audit invariance (zero source-level shadowing gaps)
        gaps = setup_agents.audit_permissions(list(agents.values()), setup_agents.ALL_TARGETS)
        source_gaps = [g for g in gaps if g.target == "source"]
        self.assertEqual(source_gaps, [])

    def test_split_orchestrator_rules_cross_harness_and_subagent_isolation(self) -> None:
        rules = setup_agents.load_rules(REPO_ROOT / "rule-sources")
        rules_by_name = {r.name: r for r in rules}
        self.assertNotIn("agent-routing", rules_by_name)
        self.assertEqual(setup_agents.RULE_PRIORITY, ("orchestrator-workflow", "commit-and-pr-gate"))

        # Defensive Antigravity byte-limit checks and orchestrator-workflow target size
        for rule_name in (
            "shared-guardrails",
            "git-and-exemptions",
            "orchestrator-workflow",
            "commit-and-pr-gate",
        ):
            rendered = setup_agents.render_agy_rule(rules_by_name[rule_name])
            self.assertLessEqual(
                len(rendered.encode("utf-8")), setup_agents.AGY_RULE_BYTE_LIMIT
            )
        ow_bytes = (REPO_ROOT / "rule-sources" / "orchestrator-workflow.md").stat().st_size
        self.assertLessEqual(ow_bytes, 20000)

        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir) / "home"
            sync = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "--home", str(home)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(sync.returncode, 0, sync.stderr)

            # Zero stale agent-routing references across all 4 harnesses
            for rel_dir in (
                ".config/opencode",
                ".claude/agents",
                ".claude/rules",
                ".codex",
                ".gemini/config",
            ):
                base = home / rel_dir
                self.assertTrue(base.is_dir(), f"Missing output dir {base}")
                for file_path in sorted(base.rglob("*")):
                    if file_path.is_file():
                        content = file_path.read_text(encoding="utf-8")
                        self.assertNotIn(
                            "agent-routing",
                            content,
                            f"Stale agent-routing ref in {file_path}",
                        )

            # RULE_PRIORITY ordering on OpenCode, Antigravity, and Codex
            for orch_path in (
                home / ".config" / "opencode" / "agents" / "orchestrator.md",
                home / ".gemini" / "config" / "agents" / "orchestrator.md",
            ):
                text = orch_path.read_text(encoding="utf-8")
                idx_ow = text.index("<!-- rule: orchestrator-workflow -->")
                idx_cpg = text.index("<!-- rule: commit-and-pr-gate -->")
                self.assertLess(idx_ow, idx_cpg, f"Wrong rule order in {orch_path}")
                for later_rule in ("caveman", "coding-standards"):
                    marker = f"<!-- rule: {later_rule} -->"
                    if marker in text:
                        self.assertLess(idx_cpg, text.index(marker), f"{later_rule} before priority rules")

            codex_agents_md = (home / ".codex" / "AGENTS.md").read_text(encoding="utf-8")
            idx_cx_ow = codex_agents_md.index("<!-- rule: orchestrator-workflow -->")
            idx_cx_cpg = codex_agents_md.index("<!-- rule: commit-and-pr-gate -->")
            self.assertLess(idx_cx_ow, idx_cx_cpg)

            # Subagent isolation: none of the 4 subagents receive orchestrator-only rules
            for sub_name in ("explorer", "advisor", "implementer-simple", "implementer-complex"):
                for agent_file in (
                    home / ".config" / "opencode" / "agents" / f"{sub_name}.md",
                    home / ".gemini" / "config" / "agents" / f"{sub_name}.md",
                ):
                    sub_text = agent_file.read_text(encoding="utf-8")
                    for forbidden in ("orchestrator-workflow", "commit-and-pr-gate", "agent-routing"):
                        self.assertNotIn(
                            f"<!-- rule: {forbidden} -->",
                            sub_text,
                            f"{forbidden} leaked into {agent_file}",
                        )

            # Implementer outputs carry trimmed git-and-exemptions without orchestrator scan/elevation text
            for impl_name in ("implementer-simple", "implementer-complex"):
                for agent_file in (
                    home / ".config" / "opencode" / "agents" / f"{impl_name}.md",
                    home / ".gemini" / "config" / "agents" / f"{impl_name}.md",
                ):
                    impl_text = agent_file.read_text(encoding="utf-8")
                    self.assertIn("<!-- rule: git-and-exemptions -->", impl_text)
                    self.assertIn(
                        "Implementers never switch or create branches, never request sandbox elevation",
                        impl_text,
                    )
                    for pattern in SECRET_DENYLIST_PATHS:
                        self.assertIn(pattern, impl_text)
                    for forbidden in (
                        "gitleaks",
                        "set -o pipefail",
                        "user-mediated",
                        "git diff --cached --name-only",
                    ):
                        self.assertNotIn(forbidden, impl_text, f"{forbidden} leaked into {agent_file}")

            # Orchestrator/global outputs across all 4 harnesses carry the moved commit-gate scan rules
            for orch_output in (
                home / ".config" / "opencode" / "agents" / "orchestrator.md",
                home / ".gemini" / "config" / "agents" / "orchestrator.md",
                home / ".claude" / "rules" / "commit-and-pr-gate.md",
                home / ".codex" / "AGENTS.md",
            ):
                orch_text = orch_output.read_text(encoding="utf-8")
                for required in (
                    "gitleaks protect --staged",
                    "set -o pipefail",
                    "never auto-override any hit",
                ):
                    self.assertIn(required, orch_text, f"{required} missing from {orch_output}")

    def test_claude_stale_agent_routing_rule_prune_upgrade_and_rollback(self) -> None:
        agents = list(setup_agents.load_agents(REPO_ROOT / "agent-sources"))
        rules_new = list(setup_agents.load_rules(REPO_ROOT / "rule-sources"))
        models_path = REPO_ROOT / "models.yaml"
        models_cfg = setup_agents.load_models_yaml(models_path)

        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir) / "home"
            stale_path = _write_text(
                home / ".claude" / "rules" / "agent-routing.md",
                f"<!-- {setup_agents.MANAGED_TAG} from agent-routing.md -->\nOld routing rule.\n",
            )

            # Without --prune, stale managed file remains intact
            with contextlib.redirect_stdout(io.StringIO()):
                setup_agents.install_claude(
                    home, agents, rules_new, models_cfg, models_path,
                    setup_agents.Installer(),
                    do_agents=False, do_rules=True, prune=False, agy_model_mode="tier",
                )
            self.assertTrue(stale_path.exists())
            self.assertTrue((home / ".claude" / "rules" / "commit-and-pr-gate.md").exists())

            # With --prune, stale agent-routing.md is removed
            with contextlib.redirect_stdout(io.StringIO()):
                setup_agents.install_claude(
                    home, agents, rules_new, models_cfg, models_path,
                    setup_agents.Installer(),
                    do_agents=False, do_rules=True, prune=True, agy_model_mode="tier",
                )
            self.assertFalse(stale_path.exists())
            self.assertTrue((home / ".claude" / "rules" / "commit-and-pr-gate.md").exists())
            self.assertTrue((home / ".claude" / "rules" / "orchestrator-workflow.md").exists())

            check_inst = setup_agents.Installer(check=True)
            with contextlib.redirect_stdout(io.StringIO()):
                setup_agents.install_claude(
                    home, agents, rules_new, models_cfg, models_path,
                    check_inst,
                    do_agents=False, do_rules=True, prune=True, agy_model_mode="tier",
                )
                self.assertEqual(setup_agents._finish_installer_summary(check_inst), 0)

            # Simulated rollback: replace commit-and-pr-gate with agent-routing and prune
            rules_old = [r for r in rules_new if r.name != "commit-and-pr-gate"]
            rules_old.append(
                setup_agents.RuleSource(
                    "agent-routing",
                    "Rollback routing rule.",
                    Path(tmpdir) / "agent-routing.md",
                    agents=("orchestrator",),
                )
            )
            with contextlib.redirect_stdout(io.StringIO()):
                setup_agents.install_claude(
                    home, agents, rules_old, models_cfg, models_path,
                    setup_agents.Installer(),
                    do_agents=False, do_rules=True, prune=True, agy_model_mode="tier",
                )
            self.assertTrue(stale_path.exists())
            self.assertFalse((home / ".claude" / "rules" / "commit-and-pr-gate.md").exists())

    def test_agent_sources_do_not_reference_rule_source_names(self) -> None:
        rules = setup_agents.load_rules(REPO_ROOT / "rule-sources")
        agents = setup_agents.load_agents(REPO_ROOT / "agent-sources")
        self.assertTrue(rules, "Expected at least one rule source")
        self.assertTrue(agents, "Expected at least one agent source")

        rule_stem_re = re.compile(
            r"(?<![A-Za-z0-9_-])(?:"
            + "|".join(re.escape(r.name) for r in rules)
            + r")(?:\.md)?(?![A-Za-z0-9_-])",
            re.IGNORECASE,
        )
        for agent in agents:
            for field_name, text in (("description", agent.description), ("body", agent.body)):
                matches = rule_stem_re.findall(text)
                self.assertEqual(
                    matches,
                    [],
                    f"agent-sources/{agent.name}.md {field_name} references rule source name(s): {matches}",
                )


if __name__ == "__main__":
    unittest.main()
