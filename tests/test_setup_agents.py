import argparse
import contextlib
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "setup-agents.py"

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
        _make_skill(skills_root, "skills-index", "skills-index")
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
                "skills-index": setup_agents.SkillOverride(enabled=True),
                "pack/orig-helper": setup_agents.SkillOverride(enabled=True, name="renamed-helper"),
                "pack/claude-only": setup_agents.SkillOverride(enabled=True, targets=("claude",)),
            },
        )
        resolved = setup_agents.load_skills(skills_root, cfg)

        # resolve_agent_skills_for_harness must NOT leak skills-index to any harness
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
        self.assertIn('resource: "skills-index", effect: allow', orch_text)
        self.assertIn('resource: "renamed-helper", effect: allow', orch_text)
        self.assertNotIn("claude-only", orch_text)
        self.assertNotIn("default-only", orch_text)

        self.assertNotIn("action: skill", free_text)
        self.assertIn('resource: "bound", effect: allow', sub_text)
        self.assertNotIn("skills-index", sub_text)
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

    def test_run_skills_index_rejects_unknown_agent(self) -> None:
        agent_dir = self.root / "agents"
        _write_text(
            agent_dir / "real.md",
            '---\ndescription: "R"\nmode: primary\npermissions: []\n---\nBody\n',
        )
        skills_root = self.root / "skills"
        _make_skill(skills_root, "demo", "demo")
        skills_cfg_path = _write_text(
            self.root / "skills.yaml",
            "default_enabled: false\nagents:\n  ghost: [demo]\n",
        )
        args = argparse.Namespace(
            skills_config=skills_cfg_path,
            home=self.root / "home",
            skills_index_file=None,
            dry_run=True,
            check=False,
            diff=False,
            force=False,
            prune_unmanaged=False,
        )
        with mock.patch.object(setup_agents, "AGENT_SOURCES_DIR", agent_dir), \
             mock.patch.object(setup_agents, "SKILL_SOURCES_DIR", skills_root):
            with self.assertRaises(ValueError):
                setup_agents.run_skills_index(args)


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

            bad_combo = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_PATH),
                    "--home", str(home),
                    "--skills-index",
                    "--strict-permissions",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(bad_combo.returncode, 2)

            bad_audit_combo = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT_PATH),
                    "--home", str(home),
                    "--skills-index",
                    "--audit-permissions",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(bad_audit_combo.returncode, 2)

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
            for reader_name in ("explorer", "advisor"):
                reader_text = (agy_agents_dir / f"{reader_name}.md").read_text(encoding="utf-8")
                self.assertIn("## Antigravity local file access", reader_text)
                self.assertNotIn("  - run_command", reader_text)
            self.assertTrue((home / "agy-default.zsh").is_file())
            self.assertTrue((home / "skills_index.md").is_file())

            check = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "--home", str(home), "--check"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(check.returncode, 0, check.stderr + check.stdout)


if __name__ == "__main__":
    unittest.main()
