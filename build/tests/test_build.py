"""Tests for the harness builder: the template engine, answer validation and smoke builds of both variants."""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build  # noqa: E402

CTX = {"git": True, "svn": False, "name": "World", "n": 3}


class TestRender:
    def test_variables_and_inline_if(self):
        assert build.render("hi {{name}}: {{#if git}}PR{{else}}rev{{/if}}", CTX) == "hi World: PR"

    def test_block_tags_take_their_line(self):
        text = "a\n{{#if svn}}\nsvn line\n{{else}}\ngit line\n{{/if}}\nb\n"
        assert build.render(text, CTX) == "a\ngit line\nb\n"

    def test_nested_blocks_and_expressions(self):
        text = "{{#if git and n > 2}}x{{#if not svn}}y{{/if}}{{/if}}{{#if svn}}z{{/if}}"
        assert build.render(text, CTX) == "xy"

    def test_crlf_lines_survive(self):
        assert build.render("a\r\n{{#if git}}\r\nb\r\n{{/if}}\r\n", CTX) == "a\r\nb\r\n"

    def test_unknown_variable_fails(self):
        with pytest.raises(build.BuildError, match="unknown template value"):
            build.render("{{nope}}", CTX)

    def test_unknown_flag_fails(self):
        with pytest.raises(build.BuildError, match="unknown name"):
            build.render("{{#if nope}}x{{/if}}", CTX)

    def test_unclosed_block_fails(self):
        with pytest.raises(build.BuildError, match="unclosed"):
            build.render("{{#if git}}x", CTX)

    def test_non_string_values_render_as_json(self):
        assert build.render("{{people}}", {"people": ["Alex", "Robin"]}) == '["Alex", "Robin"]'


class TestAnswers:
    def test_examples_validate(self):
        git = build.example_answers("git")
        svn = build.example_answers("svn")
        assert git["vcs"] == "git" and git["main_branch"] == "master"
        assert svn["vcs"] == "svn" and "main_branch" not in svn

    def test_missing_required_answer(self):
        with pytest.raises(build.BuildError, match="project_name: missing"):
            build.validate({"vcs": "git", "mode": "single", "user_name": "Alex"})

    def test_bad_choice_and_pattern(self):
        answers = build.example_answers("git")
        answers["deploy"] = "moon"
        answers["color_primary"] = "purple"
        with pytest.raises(build.BuildError) as info:
            build.validate(answers)
        assert "deploy:" in str(info.value) and "color_primary:" in str(info.value)

    def test_user_must_be_in_people(self):
        answers = build.example_answers("svn")
        answers["people"] = ["Robin"]
        with pytest.raises(build.BuildError, match="user_name must be one of people"):
            build.validate(answers)

    def test_context_flags(self):
        ctx = build.context(build.example_answers("svn"))
        assert ctx["svn"] and ctx["multiuser"] and ctx["open"] and not ctx["strict"]
        assert ctx["main"] == "trunk" and ctx["review_field"] == "rev" and ctx["dev"] == "Robin"
        ctx = build.context(build.example_answers("git"))
        assert ctx["git"] and ctx["single"] and ctx["analyst"] and ctx["review_field"] == "pr"
        assert "analyst" in json.loads(ctx["roles_json"])

    def test_advanced_defaults_and_bounds(self):
        answers = build.validate(build.example_answers("git"))
        assert answers["compact_window"] == 300000 and answers["watch_quiet_seconds"] == 120
        assert answers["watch_hold_seconds"] == 600
        ctx = build.context(answers)
        assert ctx["compact_window_k"] == "300k" and ctx["reload_budget"] == 20000
        assert answers["agent_compact_window"] == 300000 and ctx["agent_window_k"] == "300k"
        assert answers["deny_tools"] == ["Artifact"] and ctx["has_deny_tools"] and ctx["has_executor_deny_tools"]
        answers["compact_window"] = 50
        with pytest.raises(build.BuildError, match="compact_window: 50 is not between 100000 and 1000000"):
            build.validate(answers)

    def test_shade(self):
        assert build.shade("#8b5cf6", 0.1) != "#8b5cf6"
        assert build.shade("#000000", -0.5) == "#000000"
        assert build.shade("#ffffff", 0.5) == "#ffffff"


BASE_CSS = build.TEMPLATE_DIR / "_claude" / "board" / "taskboard" / "web" / "static" / "base.css"


def text_pairs(colors: dict) -> dict:
    """The contrast of every text the board shows in a derived colour, worst surface of its theme."""
    def worst(color, theme):
        return min(build.contrast(color, surface) for surface in build.SURFACES[theme])
    return {
        "button": build.contrast(colors["color_on_primary"], colors["color_primary"]),
        "hovered button": build.contrast(build.SURFACES["dark"][0], colors["color_primary_hover"]),
        "link": worst(colors["color_link"], "dark"),
        "accent": worst(colors["color_accent"], "dark"),
        "button, light": build.contrast(colors["color_on_primary_light"], colors["color_primary_light"]),
        "hovered button, light": build.contrast(build.SURFACES["light"][0], colors["color_primary_hover_light"]),
        "link, light": worst(colors["color_link_light"], "light"),
        "accent, light": worst(colors["color_accent_light"], "light"),
    }


class TestBoardColors:
    def test_contrast_is_the_wcag_ratio(self):
        assert build.contrast("#000000", "#ffffff") == pytest.approx(21.0)
        assert build.contrast("#ffffff", "#000000") == pytest.approx(21.0)
        assert build.contrast("#777777", "#777777") == pytest.approx(1.0)
        assert build.contrast("#ffffff", "#8b5cf6") == pytest.approx(4.23, abs=0.005)
        assert build.contrast("#1f9687", "#efeff4") == pytest.approx(3.18, abs=0.005)

    def test_the_surfaces_are_those_of_the_stylesheet(self):
        css = BASE_CSS.read_text(encoding="utf-8")
        dark, light = css.split(':root[data-theme="light"] {', 1)
        for theme, block in (("dark", dark), ("light", light)):
            found = [re.search(rf"--tb-{name}: (#[0-9a-f]{{6}});", block).group(1)
                     for name in ("bg", "surface", "surface-raised")]
            assert tuple(found) == build.SURFACES[theme]
            assert re.search(r"--tb-art-base: (#[0-9a-f]{6});", block).group(1) == build.SURFACES[theme][0]
        # The hovered button's text is the page colour, and no text is set in the primary itself.
        assert re.search(r"\.tb-btn:hover \{[^}]*color: var\(--tb-bg\);", css)
        for sheet in BASE_CSS.parent.glob("*.css"):
            assert not re.search(r"(?<![-\w])color: var\(--tb-primary", sheet.read_text(encoding="utf-8")), sheet.name

    @pytest.mark.parametrize("primary, accent", [
        ("#8b5cf6", "#2dd4bf"), ("#7c3aed", "#2dd4bf"), ("#2563eb", "#f59e0b"), ("#dc2626", "#16a34a"),
        ("#000000", "#ffffff"), ("#ffffff", "#000000"), ("#fde047", "#111827"), ("#0f172a", "#f8fafc"),
        ("#808080", "#808080"), ("#7f7f00", "#ff00ff"), ("#00ffff", "#0000ff")])
    def test_every_text_is_readable(self, primary, accent):
        colors = build.board_colors(primary, accent)
        low = {name: round(value, 2) for name, value in text_pairs(colors).items() if value < build.MIN_CONTRAST}
        assert not low
        assert all(re.fullmatch(r"#[0-9a-f]{6}", value)
                   for name, value in colors.items() if name != "color_primary_rgb")
        assert colors["color_on_primary"] in build.ON_PRIMARY and colors["color_on_primary_light"] in build.ON_PRIMARY

    def test_a_colour_that_is_readable_does_not_move(self):
        # The values of the fixed steps: the given colours in the dark theme, hover and link lighter, light darker.
        colors = build.board_colors("#3b82f6", "#14b8a6")
        assert colors["color_primary"] == "#3b82f6" and colors["color_accent"] == "#14b8a6"
        assert colors["color_primary_hover"] == build.shade("#3b82f6", 0.10)
        assert colors["color_link"] == build.shade("#3b82f6", 0.12)
        assert colors["color_primary_light"] == build.shade("#3b82f6", -0.08)
        assert colors["color_primary_hover_light"] == build.shade("#3b82f6", -0.16)
        assert colors["color_link_light"] == build.shade("#3b82f6", -0.14)
        assert colors["color_accent_light"] == build.shade("#14b8a6", -0.15)
        assert (colors["color_on_primary"], colors["color_on_primary_light"]) == ("#1a1a1a", "#ffffff")
        assert colors["color_primary_rgb"] == "59, 130, 246"

    def test_the_default_colours_move_only_where_they_were_unreadable(self):
        colors = build.board_colors("#8b5cf6", "#2dd4bf")
        assert colors["color_link"] == build.shade("#8b5cf6", 0.12) and colors["color_accent"] == "#2dd4bf"
        assert colors["color_primary_light"] == build.shade("#8b5cf6", -0.08)
        assert colors["color_link_light"] == build.shade("#8b5cf6", -0.14)
        # White on the primary had 4.23 and the light theme's accent 3.18 on its raised surface: both moved a little.
        assert colors["color_primary"] == "#8452f5" and colors["color_on_primary"] == "#ffffff"
        assert colors["color_accent_light"] == "#19786c"
        # What hangs on the primary follows it: the hover colour keeps its distance, the rgb value is the new one.
        assert colors["color_primary"] == build.shade("#8b5cf6", -0.02)
        assert colors["color_primary_hover"] == build.shade("#8b5cf6", 0.08) != build.shade("#8b5cf6", 0.10)
        assert colors["color_primary_rgb"] == "132, 82, 245"

    @pytest.mark.parametrize("primary, text, lighter", [
        ("#8b5cf6", "#ffffff", False), ("#617f61", "#ffffff", False),   # white is the better text: darker
        ("#808080", "#1a1a1a", True), ("#688668", "#1a1a1a", True)])    # the dark text is: lighter
    def test_a_mid_tone_moves_away_from_the_better_text(self, primary, text, lighter):
        assert max(build.contrast(primary, candidate) for candidate in build.ON_PRIMARY) < build.MIN_CONTRAST
        colors = build.board_colors(primary, "#2dd4bf")
        assert colors["color_on_primary"] == text and colors["color_primary"] != primary
        assert (build.contrast(colors["color_primary"], "#000000") > build.contrast(primary, "#000000")) == lighter
        # Not further than needed: one step back is not readable.
        back = build.shade(colors["color_primary"], -build.CONTRAST_STEP if lighter else build.CONTRAST_STEP)
        assert build.contrast(back, text) < build.MIN_CONTRAST

    def test_the_text_on_a_button_is_the_readable_one(self):
        # On the light theme's shade of this grey only the white text is readable; on the grey itself only the dark.
        colors = build.board_colors("#8a8a8a", "#2dd4bf")
        assert colors["color_primary_light"] == build.shade("#8a8a8a", -0.08)
        assert (colors["color_on_primary"], colors["color_on_primary_light"]) == ("#1a1a1a", "#ffffff")
        assert colors["color_primary"] == "#8a8a8a"
        # One text readable means the other is not: at the point where both are equal they have about 4.2.
        for value in range(0, 256, 5):
            grey = f"#{value:02x}{value:02x}{value:02x}"
            assert min(build.contrast(grey, text) for text in build.ON_PRIMARY) < build.MIN_CONTRAST

    def test_the_build_writes_them_into_the_stylesheet(self, tmp_path):
        answers = build.example_answers("git")
        build.build(answers, tmp_path / "out")
        static = tmp_path / "out" / ".claude" / "board" / "taskboard" / "web" / "static"
        css = (static / "base.css").read_text(encoding="utf-8")
        colors = build.board_colors(answers["color_primary"], answers["color_accent"])
        dark, light = css.split(':root[data-theme="light"] {', 1)
        assert f"--tb-primary: {colors['color_primary']};" in dark and f"--tb-link: {colors['color_link']};" in dark
        assert f"--tb-accent: {colors['color_accent_light']};" in light
        assert f"--tb-on-primary: {colors['color_on_primary_light']};" in light


@pytest.mark.parametrize("vcs", ["git", "svn"])
def test_the_rules_every_agent_gets(tmp_path, vcs):
    answers = build.example_answers(vcs)
    answers.update(analyst=True, mode="multi", people=["Alex", "Robin"], user_name="Alex", ownership="strict")
    out = tmp_path / "out"
    build.build(answers, out)
    agents = {path.stem: path.read_text(encoding="utf-8") for path in (out / ".claude" / "agents").glob("*.md")}
    assert set(agents) == {"executor", "executor-light", "reviewer", "analyst", "researcher"}
    methodology = (out / "AI" / "Methodology.md").read_text(encoding="utf-8")
    texts = dict(agents, methodology=methodology)
    for path in (out / ".claude" / "skills").glob("*/SKILL.md"):
        texts[path.parent.name] = path.read_text(encoding="utf-8")

    # Every agent is led to the project's own rules: the light executor through the executor's file.
    assert "## Rules for agents" in (out / "AI" / "Context.md").read_text(encoding="utf-8")
    for name in ("executor", "reviewer", "analyst", "researcher"):
        assert "`AI/Context.md`" in agents[name], name
    assert "Read `.claude/agents/executor.md` first" in agents["executor-light"]
    for name in ("analyst", "researcher"):
        assert 'the section "Rules for agents" of `AI/Context.md`' in agents[name], name

    # A process is stopped by its recorded pid only, and never the program that holds a port.
    for name, text in texts.items():
        flat = " ".join(text.split())
        assert "id or port" not in flat and "lsof -i :" not in flat and "findstr :" not in flat.replace(
            "findstr LISTENING | findstr :", ""), name
    for name in ("executor", "reviewer", "methodology", "supervisor", "coordinator"):
        assert "port or name lookup" in " ".join(texts[name].split()), name

    # Each agent works in a scratch folder of its own.
    for name in ("executor", "reviewer", "analyst", "researcher", "methodology"):
        assert 'mktemp -d "<scratch directory>/' in texts[name], name

    # git only: the pull request text is a file per task, and the branch is released after the last push.
    git_rules = {"executor": ("AI/Temp/reports/<task id>-pr.md", "gh pr create --body-file", "git switch --detach"),
                 "executor-light": ("git switch --detach",),
                 "reviewer": ("git worktree add --detach <tmp> origin/<branch>",),
                 "task-delegate": ("AI/Temp/reports/<id>-pr.md", "gh pr create --body-file", "git switch --detach",
                                   """gh pr view <n> --json body -q '.body | contains("<id>")'"""),
                 "task-land": ("merge-base --is-ancestor HEAD",),
                 "methodology": ("AI/Temp/reports/<task id>-pr.md", "git switch --detach")}
    for name, phrases in git_rules.items():
        for phrase in phrases:
            assert (phrase in texts[name]) == (vcs == "git"), (name, phrase)
    if vcs == "svn":
        assert not any("--detach" in text or "gh pr" in text for text in texts.values())


@pytest.mark.parametrize("vcs", ["git", "svn"])
def test_smoke_build(tmp_path, vcs):
    answers = build.example_answers(vcs)
    out = tmp_path / "out"
    zip_path = tmp_path / "harness.zip"
    written = build.build(answers, out, zip_path)
    assert zip_path.exists() and "CLAUDE.md" in written and "harness-answers.json" in written
    assert (out / "AI" / "Methodology.md").exists()
    assert (out / ".claude" / "svn" / "sv.py").exists() == (vcs == "svn")
    assert (out / "harness.gitignore").exists() == (vcs == "git")
    assert (out / "svn-ignore.txt").exists() == (vcs == "svn")
    multiuser = answers["mode"] == "multi"
    assert (out / ".claude" / "skills" / "coordinator" / "SKILL.md").exists() == multiuser
    assert (out / ".claude" / "agents" / "analyst.md").exists() == bool(answers["analyst"])
    for state in ("00-Conception", "08-Dropped"):
        assert (out / "AI" / "Tasks" / state / ".gitkeep").exists()
    assert [p.name for p in (out / ".claude" / "board" / "brand").iterdir()] == ["README.md"]   # images are the project's
    # Rendered files: valid JSON, no leftover tags, no template-only names.
    for path in out.rglob("*"):
        rel = path.relative_to(out).as_posix()
        if path.is_dir() or "web/templates" in rel:
            continue
        if path.suffix == ".json":
            json.loads(path.read_text(encoding="utf-8"))
        if path.suffix in (".md", ".json", ".css", ".txt"):
            text = path.read_text(encoding="utf-8")
            assert "{{" not in text, rel
            assert not re.search(r"ChronoSys|BTLWebViewer|Ellishia|lignocam", text), rel
    board = json.loads((out / ".claude" / "board" / "board.json").read_text(encoding="utf-8"))
    assert board["vcs"] == vcs
    assert board["ownership"] == ("open" if vcs == "svn" else "strict")
    settings = json.loads((out / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert ("WorktreeCreate" in settings["hooks"]) == (vcs == "svn")


def test_advanced_answers_reach_the_output(tmp_path):
    answers = build.example_answers("git")
    answers.update({"compact_window": 200000, "watch_quiet_seconds": 300, "board_idle_minutes": 0,
                    "watch_hold_seconds": 0})
    out = tmp_path / "out"
    build.build(answers, out)
    settings = json.loads((out / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert settings["autoCompactWindow"] == 200000
    assert settings["env"]["CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS"] == "100000"
    board = json.loads((out / ".claude" / "board" / "board.json").read_text(encoding="utf-8"))
    assert board["watch"]["quiet_seconds"] == 300 and board["watch"]["board_idle_minutes"] == 0
    assert board["watch"]["hold_seconds"] == 0 and "hours" not in board["watch"]
    assert "200k tokens" in (out / ".claude" / "skills" / "supervisor" / "SKILL.md").read_text(encoding="utf-8")
    questions = build.load_questions()
    assert [q["id"] for q in questions if q.get("advanced")][:3] == ["testing", "review", "compact_window"]


class TestQuality:
    """The quality preset sets the defaults of `testing` and `review`; each can be answered on its own."""

    @pytest.mark.parametrize("quality, testing, review", [
        (None, "extensive", True), ("thorough", "extensive", True), ("balanced", "medium", True),
        ("simple", "low", False)])
    def test_presets(self, quality, testing, review):
        answers = build.example_answers("git")
        for key in ("quality", "testing", "review"):
            answers.pop(key, None)
        if quality:
            answers["quality"] = quality
        done = build.validate(answers)
        assert (done["quality"], done["testing"], done["review"]) == (quality or "thorough", testing, review)
        ctx = build.context(answers)
        assert ctx["review"] is review and ctx["testing"] == testing and ctx[f"tests_{testing}"]
        assert [ctx[f"tests_{level}"] for level in ("extensive", "medium", "low", "off")].count(True) == 1

    def test_each_setting_overrides_the_preset(self):
        answers = build.example_answers("git")
        answers.update({"quality": "simple", "testing": "off", "review": True})
        done = build.validate(answers)
        assert (done["testing"], done["review"]) == ("off", True)
        answers.update({"quality": "thorough", "testing": "extensive", "review": "no"})
        assert build.validate(answers)["review"] is False
        answers["testing"] = "some"
        with pytest.raises(build.BuildError, match="testing: 'some' is not one of"):
            build.validate(answers)

    def test_the_default_build_is_the_thorough_one(self, tmp_path):
        answers = build.example_answers("git")
        for key in ("quality", "testing", "review"):
            answers.pop(key, None)
        build.build(answers, tmp_path / "plain")
        build.build({**answers, "quality": "thorough", "testing": "extensive", "review": True}, tmp_path / "named")
        for path in (tmp_path / "plain").rglob("*"):
            if path.is_file():
                assert path.read_bytes() == (tmp_path / "named" / path.relative_to(tmp_path / "plain")).read_bytes()
        board = json.loads((tmp_path / "plain" / ".claude" / "board" / "board.json").read_text(encoding="utf-8"))
        assert list(board["type_rules"]) == ["research"]
        assert (tmp_path / "plain" / ".claude" / "agents" / "reviewer.md").exists()

    @pytest.mark.parametrize("vcs", ["git", "svn"])
    @pytest.mark.parametrize("testing, review", [("extensive", False), ("medium", True), ("low", False),
                                                 ("off", True), ("off", False)])
    def test_every_combination_builds(self, tmp_path, vcs, testing, review):
        answers = build.example_answers(vcs)
        answers.update({"testing": testing, "review": review})
        out = tmp_path / "out"
        build.build(answers, out)
        for path in out.rglob("*"):
            rel = path.relative_to(out).as_posix()
            if path.is_dir() or "web/templates" in rel:
                continue
            if path.suffix == ".json":
                json.loads(path.read_text(encoding="utf-8"))
            if path.suffix in (".md", ".json", ".css", ".txt"):
                assert "{{" not in path.read_text(encoding="utf-8"), rel

        def text(rel):
            return (out / rel).read_text(encoding="utf-8")

        manifesto = text("AI/Testing.md")
        assert f"Level: **{testing}**" in manifesto
        assert [f"## {name}:" in manifesto for name in ("Extensive", "Medium", "Low", "Off")] == \
            [testing == level for level in ("extensive", "medium", "low", "off")]
        assert ("The reviewer judges tests against this level" in manifesto) == review
        executor = text(".claude/agents/executor.md")
        assert "AI/Testing.md" in executor and f"level is **{testing}**" in executor
        assert ("add a parity test" in executor) == (testing in ("extensive", "medium"))
        assert "Every behavior change has a test" not in executor      # the rule lives in the manifesto only
        assert "Untested new functionality" not in text("AI/Context.md")

        assert (out / ".claude" / "agents" / "reviewer.md").exists() == review
        board = json.loads(text(".claude/board/board.json"))
        skipping = [name for name in board["type_rules"] if name != "research"]
        assert skipping == ([] if review else [name for name in answers["task_types"] if name != "research"])
        methodology, land, delegate = (text("AI/Methodology.md"), text(".claude/skills/task-land/SKILL.md"),
                                       text(".claude/skills/task-delegate/SKILL.md"))
        assert ("runs **without code review**" in methodology) == (not review)
        assert ("## Reviewer verdict" in land) == review and ("## Executor hand-back" in land) == (not review)
        assert ("| `reviewer` |" in delegate) == review and ("**Reviewer**" in delegate) == review
        if not review:
            for name, body in (("Methodology", methodology), ("task-land", land), ("task-delegate", delegate),
                               ("supervisor", text(".claude/skills/supervisor/SKILL.md")),
                               ("Tasks/README", text("AI/Tasks/README.md"))):
                assert "reviewer approved" not in body and "codereview" not in body, name

    def test_a_board_without_review_loads_and_skips_04(self, tmp_path):
        answers = build.example_answers("git")
        del answers["testing"], answers["review"]      # completed answers carry them; the preset sets them anew
        answers["quality"] = "simple"
        out = tmp_path / "out"
        build.build(answers, out)
        script = ("import sys; sys.path.insert(0, '.claude/board')\n"
                  "from taskboard.config import load_board_config\n"
                  "from taskboard import workflow\n"
                  "config = load_board_config('.claude/board/board.json', with_local=False)\n"
                  "print(sorted(workflow.unused_states(config['types'], config['type_rules'])))\n"
                  "print(workflow.allowed_moves('bug', '03-Implementation', config['type_rules']))\n"
                  "print(workflow.allowed_moves('research', '03-Implementation', config['type_rules']))\n")
        done = subprocess.run([sys.executable, "-c", script], cwd=out, capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        unused, bug, research = done.stdout.splitlines()
        assert unused == "['04-CodeReview']"
        assert "04-CodeReview" not in bug and "07-Done" in bug and "06-Deploy" in bug
        assert "06-Deploy" not in research and "07-Done" in research


class TestVersion:
    def test_the_version_has_the_newest_changelog_entry(self):
        version = build.toolkit_version()
        entries = build.changelog()
        assert entries and entries[0][0] == version, "CHANGELOG.md: the first entry must be the one of VERSION"
        keys = [build.version_key(entry[0]) for entry in entries]
        assert keys == sorted(set(keys), reverse=True), "CHANGELOG.md: entries newest first, each version once"

    def test_every_entry_has_the_fixed_parts(self):
        for version, _date, text in build.changelog():
            for part in ("**For the agents**", "**Upgrade steps**", "**Settings**"):
                assert part in text, f"CHANGELOG.md {version}: {part} is missing"

    def test_a_malformed_version_is_refused(self, tmp_path, monkeypatch):
        (tmp_path / "VERSION").write_text("1.0\n", encoding="utf-8")
        monkeypatch.setattr(build, "VERSION_FILE", tmp_path / "VERSION")
        with pytest.raises(build.BuildError, match="major.minor.patch"):
            build.toolkit_version()

    @pytest.mark.parametrize("vcs", ["git", "svn"])
    def test_the_build_records_version_and_hashes(self, tmp_path, vcs):
        out = tmp_path / "out"
        written = build.build(build.example_answers(vcs), out)
        manifest = json.loads((out / build.MANIFEST).read_text(encoding="utf-8"))
        assert manifest["version"] == build.toolkit_version()
        assert (out / build.CHANGELOG_OUT).read_bytes() == build.CHANGELOG_FILE.read_bytes()
        for source, rel in build.LICENSE_OUT:
            assert (out / rel).read_bytes() == source.read_bytes() and rel in manifest["files"], rel
        assert set(manifest["files"]) == set(written) - {build.MANIFEST, build.ANSWERS}
        on_disk = {path.relative_to(out).as_posix() for path in out.rglob("*") if path.is_file()}
        assert on_disk == set(written)
        for rel, digest in manifest["files"].items():
            assert digest == build.file_hash(out / rel), rel

    def test_the_license_and_the_notice_belong_together(self):
        license_text = (build.ROOT / "LICENSE").read_text(encoding="utf-8")
        notice = (build.ROOT / "NOTICE").read_text(encoding="utf-8")
        assert "Apache License" in license_text and "Version 2.0, January 2004" in license_text
        assert "END OF TERMS AND CONDITIONS" in license_text
        assert notice.startswith("AI Coding Toolkit\nCopyright ") and "Apache License, Version 2.0" in notice
        for _source, rel in build.LICENSE_OUT:        # the notice tells a project where the two files are
            assert rel in notice, rel
        assert "\r" not in license_text + notice

    def test_the_hash_ignores_converted_line_endings_of_text(self, tmp_path):
        (tmp_path / "lf.md").write_bytes(b"a\nb\n")
        (tmp_path / "crlf.md").write_bytes(b"a\r\nb\r\n")
        (tmp_path / "lf.bin").write_bytes(b"a\0\nb\n")
        (tmp_path / "crlf.bin").write_bytes(b"a\0\r\nb\r\n")
        assert build.file_hash(tmp_path / "lf.md") == build.file_hash(tmp_path / "crlf.md")
        assert build.file_hash(tmp_path / "lf.bin") != build.file_hash(tmp_path / "crlf.bin")


class TestUpgrade:
    """A project is a build; an older toolkit is faked through the manifest's hashes and version."""
    SKILL = ".claude/skills/supervisor/SKILL.md"
    AGENT = ".claude/agents/executor.md"
    DOC = "AI/Methodology.md"
    TOOL = ".claude/board/tb.py"

    @pytest.fixture
    def project(self, tmp_path):
        out = tmp_path / "project"
        build.build(build.example_answers("git"), out)
        return out

    @staticmethod
    def manifest(project) -> dict:
        return json.loads((project / build.MANIFEST).read_text(encoding="utf-8"))

    @staticmethod
    def set_manifest(project, **changes):
        manifest = TestUpgrade.manifest(project)
        for key, value in changes.items():
            if key == "version":
                manifest["version"] = value
            elif value is None:
                del manifest["files"][key]
            else:
                manifest["files"][key] = value
        (project / build.MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")

    def old_build(self, project, rel, text="from the older toolkit\n"):
        """`rel` as an older toolkit built it and nobody touched it since."""
        (project / rel).write_text(text, encoding="utf-8")
        self.set_manifest(project, **{rel: build.file_hash(project / rel)})

    @staticmethod
    def group(report: str, key: str) -> list:
        lines = report.splitlines()
        start = next((i for i, line in enumerate(lines) if line.startswith(f"{key} (")), None)
        if start is None:
            return []
        end = next(i for i in range(start, len(lines)) if not lines[i])
        return [line.strip() for line in lines[start + 1:end]]

    def test_a_fresh_build_has_nothing_to_do(self, project):
        report = build.upgrade(project)
        assert not any(self.group(report, key) for key, _ in build.UPGRADE_GROUPS)
        assert f"unchanged: {len(self.manifest(project)['files'])} files" in report
        assert "Changelog" not in report                          # same version: no entry is newer

    def test_every_case_in_the_report_and_nothing_changes_without_apply(self, project):
        self.old_build(project, self.SKILL)                                           # replace
        (project / self.AGENT).unlink(); self.set_manifest(project, **{self.AGENT: None})          # add
        (project / ".claude/skills/gone").mkdir()
        self.old_build(project, ".claude/skills/gone/SKILL.md")                       # remove
        self.old_build(project, self.DOC); (project / self.DOC).write_text("edited too\n", encoding="utf-8")  # merge
        (project / self.TOOL).write_text("# local fix\n", encoding="utf-8")           # kept
        self.old_build(project, ".claude/old.md"); (project / ".claude/old.md").write_text("mine\n", encoding="utf-8")
        (project / "CLAUDE.md").unlink()                                              # missing
        self.set_manifest(project, **{"AI/Context.md": "0" * 64})                     # own: its template changed
        (project / "AI/Context.md").write_text("the project's context\n", encoding="utf-8")
        (project / "AI/SupervisorHandover.md").write_text("live state\n", encoding="utf-8")   # own, template same
        (project / "SETUP.md").unlink()                                               # setup only: not brought back
        before = {path: path.read_bytes() for path in project.rglob("*") if path.is_file()}

        report = build.upgrade(project)
        assert self.group(report, "replace") == [self.SKILL]
        assert self.group(report, "add") == [self.AGENT]
        assert self.group(report, "remove") == [".claude/skills/gone/SKILL.md"]
        assert self.group(report, "merge") == [self.DOC]
        assert self.group(report, "kept") == [self.TOOL]
        assert self.group(report, "orphan") == [".claude/old.md"]
        assert self.group(report, "missing") == ["CLAUDE.md"]
        assert self.group(report, "own") == ["AI/Context.md"]
        assert "SETUP.md" not in report and "SupervisorHandover" not in report
        assert "nothing was changed" in report
        assert before == {path: path.read_bytes() for path in project.rglob("*") if path.is_file()}

    def test_apply(self, project, tmp_path):
        fresh = tmp_path / "fresh"
        build.build(build.example_answers("git"), fresh)
        self.old_build(project, self.SKILL)
        (project / self.AGENT).unlink(); self.set_manifest(project, **{self.AGENT: None})
        (project / ".claude/skills/gone").mkdir()
        self.old_build(project, ".claude/skills/gone/SKILL.md")
        self.old_build(project, self.DOC); (project / self.DOC).write_text("edited too\n", encoding="utf-8")
        (project / self.TOOL).write_text("# local fix\n", encoding="utf-8")
        self.set_manifest(project, version="0.9.0", **{"AI/Context.md": "0" * 64})
        (project / "AI/Context.md").write_text("the project's context\n", encoding="utf-8")

        report = build.upgrade(project, apply=True)
        assert f"0.9.0 -> {build.toolkit_version()}" in report and "Changelog since 0.9.0" in report
        for rel in (self.SKILL, self.AGENT):
            assert (project / rel).read_bytes() == (fresh / rel).read_bytes()
        assert not (project / ".claude/skills/gone").exists()
        assert (project / self.DOC).read_text(encoding="utf-8") == "edited too\n"
        assert (project / self.TOOL).read_text(encoding="utf-8") == "# local fix\n"
        assert (project / "AI/Context.md").read_text(encoding="utf-8") == "the project's context\n"
        for rel in (self.DOC, "AI/Context.md"):
            assert (project / build.CANDIDATES / rel).read_bytes() == (fresh / rel).read_bytes()
        assert self.manifest(project) == self.manifest(fresh)

        again = build.upgrade(project)                 # the manifest is current: what is left are the local edits
        assert self.group(again, "kept") == sorted([self.TOOL, self.DOC])
        assert self.group(again, "pending") == sorted([self.DOC, "AI/Context.md"])
        assert not self.group(again, "merge") and not self.group(again, "replace")
        (project / build.CANDIDATES / self.DOC).unlink()
        assert self.group(build.upgrade(project), "pending") == ["AI/Context.md"]

    def test_a_project_without_a_manifest(self, project):
        (project / build.MANIFEST).unlink()
        (project / self.SKILL).write_text("older or edited, nobody knows\n", encoding="utf-8")
        (project / "AI/Context.md").write_text("the project's context\n", encoding="utf-8")
        report = build.upgrade(project, apply=True)
        assert "no version (built before 1.0.0)" in report and "No manifest in the project" in report
        assert "(every entry: the project has no version)" in report and "## 1.0.0" in report
        assert self.group(report, "merge") == [self.SKILL] and not self.group(report, "own")
        assert (project / self.SKILL).read_text(encoding="utf-8") == "older or edited, nobody knows\n"
        assert self.manifest(project)["version"] == build.toolkit_version()

    def test_converted_line_endings_are_not_an_edit(self, project):
        path = project / self.DOC
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        assert not self.group(build.upgrade(project), "kept")

    def test_new_settings_are_reported_and_recorded(self, project, tmp_path):
        answers = tmp_path / "answers.json"
        recorded = json.loads((project / build.ANSWERS).read_text(encoding="utf-8"))
        del recorded["watch_hold_seconds"]
        answers.write_text(json.dumps(recorded), encoding="utf-8")
        (project / build.ANSWERS).unlink()             # the project keeps its answers outside the checkout
        report = build.upgrade(project, answers, apply=True)
        assert "New settings, default used" in report and "  watch_hold_seconds = 600" in report
        assert json.loads(answers.read_text(encoding="utf-8"))["watch_hold_seconds"] == 600
        assert not (project / build.ANSWERS).exists()

    def test_refusals(self, project, tmp_path):
        with pytest.raises(build.BuildError, match="not a project with a harness"):
            build.upgrade(tmp_path)
        self.set_manifest(project, version="99.0.0")
        with pytest.raises(build.BuildError, match="this toolkit is the older"):
            build.upgrade(project)
        (project / build.ANSWERS).unlink()
        with pytest.raises(build.BuildError, match="pass the project's answers with --answers"):
            build.upgrade(project)

    def test_apply_tells_the_supervisor_once(self, project):
        handover = project / build.HANDOVER
        assert "Harness updated" not in build.upgrade(project, apply=True) + handover.read_text(encoding="utf-8")
        self.set_manifest(project, version="0.8.0")
        assert "tells the supervisor to read the changelog" in build.upgrade(project, apply=True)
        lines = handover.read_text(encoding="utf-8").splitlines()
        news = f'- Harness updated 0.8.0 -> {build.toolkit_version()}: read "For the agents" in ' \
               ".claude/harness-changelog.md (entries above 0.8.0), then remove this line."
        assert lines[lines.index("## Notes for the next supervisor") + 1] == news and len(news) <= 160
        assert "Harness updated" not in build.upgrade(project)          # a report writes nothing
        text = handover.read_text(encoding="utf-8").replace(f"-> {build.toolkit_version()}:", "-> 0.9.0:")
        handover.write_bytes(text.replace("\n", "\r\n").encode("utf-8"))   # unread, and a CRLF checkout
        self.set_manifest(project, version="0.9.0")
        build.upgrade(project, apply=True)
        raw = handover.read_bytes().decode("utf-8")
        assert raw.count("Harness updated") == 1 and news + "\r\n" in raw and "\n" not in raw.replace("\r\n", "")

    def test_the_supervisor_line_without_a_version_or_a_notes_heading(self, project):
        (project / build.MANIFEST).unlink()
        (project / build.HANDOVER).write_text("# Handover\n\n## In progress\n- T1\n", encoding="utf-8")
        build.upgrade(project, apply=True)
        assert (project / build.HANDOVER).read_text(encoding="utf-8").endswith(
            f'- T1\n\n- Harness updated to {build.toolkit_version()}: read "For the agents" in '
            ".claude/harness-changelog.md (every entry), then remove this line.\n")
        (project / build.HANDOVER).unlink()
        self.set_manifest(project, version="0.1.0")
        assert "tells the supervisor" not in build.upgrade(project, apply=True)

    def test_svn_hint_and_cli(self, tmp_path):
        project = tmp_path / "project"
        build.build(build.example_answers("svn"), project)
        (project / self.AGENT).unlink(); self.set_manifest(project, **{self.AGENT: None})
        script = Path(build.__file__)
        done = subprocess.run([sys.executable, str(script), "--upgrade", str(project), "--apply"],
                              capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        assert "add (1)" in done.stdout and "`svn add` the added files" in done.stdout
        assert (project / self.AGENT).is_file()


EXPERTS = [{"name": "Expert", "domain": "a definition, threshold or unit of the pricing method"},
           {"name": "Legal", "domain": "licence texts and what may be shipped", "folder": "doc/Legal"}]


class TestExperts:
    """The `experts` answer: the project side in the build, and the home of an expert session (`--expert`)."""

    @staticmethod
    def answers(vcs="git", experts=EXPERTS) -> dict:
        answers = build.example_answers(vcs)
        answers["experts"] = [dict(e) for e in experts]
        return answers

    @staticmethod
    def texts(out: Path) -> dict:
        return {path.relative_to(out).as_posix(): path.read_text(encoding="utf-8")
                for path in out.rglob("*") if path.suffix in (".md", ".json") and "/board/" not in path.as_posix()
                and path.name not in ("harness-answers.json", "harness.json", "harness-changelog.md")}

    @pytest.mark.parametrize("vcs", ["git", "svn"])
    def test_a_project_without_experts_has_no_trace_of_them(self, tmp_path, vcs):
        answers = build.example_answers(vcs)
        assert answers["experts"] == []
        old = dict(answers)
        del old["experts"]                                         # an answers file from before the question
        build.build(answers, tmp_path / "a")
        build.build(old, tmp_path / "b")
        assert self.texts(tmp_path / "a") == self.texts(tmp_path / "b")
        for rel, text in self.texts(tmp_path / "a").items():
            if rel != "SETUP.md":                                  # it says how a project gets an expert
                assert "expert" not in text.lower(), rel
        assert not (tmp_path / "a/.claude/skills/expert-ask").exists()
        board = json.loads((tmp_path / "a/.claude/board/board.json").read_text(encoding="utf-8"))
        assert board["people"] == build.context(answers)["people"]

    @pytest.mark.parametrize("vcs", ["git", "svn"])
    @pytest.mark.parametrize("count", [1, 2])
    def test_the_project_side(self, tmp_path, vcs, count):
        answers = self.answers(vcs, EXPERTS[:count])
        out = tmp_path / "out"
        build.build(answers, out)
        completed = json.loads((out / build.ANSWERS).read_text(encoding="utf-8"))
        assert completed["experts"][0] == dict(EXPERTS[0], folder="AI/Experts/Expert")
        board = json.loads((out / ".claude/board/board.json").read_text(encoding="utf-8"))
        people = build.context(answers)["people"]
        assert board["people"] == people + [e["name"] for e in EXPERTS[:count]]
        assert board["default_owner"] == people[0]
        methodology = (out / "AI/Methodology.md").read_text(encoding="utf-8")
        assert "\n### Experts\n" in methodology and "| **expert** |" in methodology
        assert "| `Expert` | a definition, threshold or unit of the pricing method | `AI/Experts/Expert/` |" \
            in methodology
        assert ("| `Legal` | licence texts and what may be shipped | `doc/Legal/` |" in methodology) == (count == 2)
        target = "Expert" if count == 1 else "<expert>"             # one expert: commands name it
        assert f"tb ask <id> --to {target} " in methodology
        skill = (out / ".claude/skills/expert-ask/SKILL.md").read_text(encoding="utf-8")
        assert skill.startswith("---\nname: expert-ask\n") and f"--to {target} " in skill
        assert ("`Expert`, `Legal`" in skill) == (count == 2)
        for rel in ("AI/SupervisorHandover.md", ".claude/skills/supervisor/SKILL.md"):
            assert "## Waiting on the expert" in (out / rel).read_text(encoding="utf-8"), rel
        for rel in (".claude/skills/task-refine/SKILL.md", ".claude/skills/task-delegate/SKILL.md",
                    ".claude/agents/executor.md", ".claude/agents/reviewer.md"):
            assert "expert" in (out / rel).read_text(encoding="utf-8"), rel
        manifest = json.loads((out / build.MANIFEST).read_text(encoding="utf-8"))
        assert ".claude/skills/expert-ask/SKILL.md" in manifest["files"]

    def test_the_board_takes_an_expert_as_a_person(self, tmp_path):
        out = tmp_path / "out"
        build.build(self.answers(), out)
        script = ("import sys; sys.path.insert(0, '.claude/board')\n"
                  "from taskboard.config import load_board_config\n"
                  "config = load_board_config('.claude/board/board.json', with_local=False)\n"
                  "print(config['people'], config['default_owner'])\n")
        done = subprocess.run([sys.executable, "-c", script], cwd=out, capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        assert done.stdout.strip() == "['Aleistar', 'Expert', 'Legal'] Aleistar"

    @pytest.mark.parametrize("experts, message", [
        ("Expert", "experts: expected a list"),
        (["Expert"], r"experts\[0\]: expected \{name, domain, folder\}"),
        ([{"name": "Expert", "domain": "x", "home": "/tmp"}], r"experts\[0\]: expected \{name, domain, folder\}"),
        ([{"name": "Two Words", "domain": "x"}], r"experts\[0\]: name must be one word"),
        ([{"name": "Aleistar", "domain": "x"}], "the name Aleistar is taken"),
        ([{"name": "Reviewer", "domain": "x"}], "the name Reviewer is taken"),
        ([{"name": "A", "domain": "x"}, {"name": "A", "domain": "y", "folder": "b"}], r"experts\[1\]: the name A"),
        ([{"name": "A", "domain": " "}], r"experts\[0\]: domain must be one line"),
        ([{"name": "A", "domain": "x | y"}], r"experts\[0\]: domain must be one line"),
        ([{"name": "A", "domain": "x\ny"}], r"experts\[0\]: domain must be one line"),
        ([{"name": "A", "domain": "x", "folder": "../out"}], r"experts\[0\]: folder must be a path inside"),
        ([{"name": "A", "domain": "x", "folder": "/abs"}], r"experts\[0\]: folder must be a path inside"),
        ([{"name": "A", "domain": "x", "folder": "f"}, {"name": "B", "domain": "y", "folder": "f"}],
         r"experts\[1\]: the folder f belongs to another expert"),
    ])
    def test_invalid_experts(self, experts, message):
        answers = build.example_answers("git")
        answers["experts"] = experts
        with pytest.raises(build.BuildError, match=message):
            build.validate(answers)

    def test_an_expert_cannot_carry_a_name_of_people(self):
        answers = build.example_answers("svn")                      # multi-user: Aleistar and Robin
        answers["experts"] = [{"name": "Robin", "domain": "x"}]
        with pytest.raises(build.BuildError, match="the name Robin is taken"):
            build.validate(answers)

    @pytest.fixture
    def project(self, tmp_path):
        out = tmp_path / "project"
        build.build(self.answers(), out)
        return out

    @pytest.mark.parametrize("vcs", ["git", "svn"])
    def test_a_new_home(self, tmp_path, vcs):
        project, home, clone = tmp_path / "project", tmp_path / "home", tmp_path / "clone"
        build.build(self.answers(vcs), project)
        report = build.expert_home(project, "Legal", home, clone)
        assert "CLAUDE.md: written" in report and "(no harness there yet" in report
        text = (home / "CLAUDE.md").read_text(encoding="utf-8")
        assert text.startswith(f"# {build.context(self.answers(vcs))['project']}: Legal (expert session)\n")
        assert "This expert answers everything that touches: licence texts and what may be shipped." in text
        assert len(build.EXPERT_BLOCK.findall(text)) == 1 and text.endswith("<!-- harness:expert end -->\n")
        assert "{{" not in text and "\r" not in text
        assert f"| `{home.as_posix()}` | this session's home" in text
        assert f"| `{project.as_posix()}` | the supervisor's checkout" in text
        assert f"`cd {clone.as_posix()} && python .claude/board/tb.py watch --for Legal --no-server --hold 0" in text
        assert "--answered-by Legal --by Legal --waiting supervisor" in text and "`doc/Legal/briefs/<id>.md`" in text
        assert ("git push" in text) == (vcs == "git") and ("svn commit" in text) == (vcs == "svn")
        assert f"AI Coding Toolkit {build.toolkit_version()} for the expert Legal" in text

    def test_an_update_replaces_only_the_block(self, project, tmp_path):
        home, clone = tmp_path / "home", tmp_path / "clone"
        build.expert_home(project, "Expert", home, clone)
        path = home / "CLAUDE.md"
        text = path.read_text(encoding="utf-8")
        assert "unchanged" in build.expert_home(project, "Expert", home, clone)
        mine = text.replace("1. (to be written with the user)", "1. The standard wins.")
        mine = build.EXPERT_BLOCK.sub("<!-- harness:expert begin: an older one -->\nold\n"
                                      "<!-- harness:expert end -->\n", mine) + "\n## My notes\n- keep\n"
        path.write_text(mine, encoding="utf-8")
        (clone / ".claude/board").mkdir(parents=True)
        (clone / ".claude/board/tb.py").write_text("", encoding="utf-8")
        report = build.expert_home(project, "Expert", home, clone, python="/opt/venv/bin/python")
        assert "generated block replaced, the rest kept" in report and "no harness there yet" not in report
        new = path.read_text(encoding="utf-8")
        assert "1. The standard wins." in new and new.endswith("\n## My notes\n- keep\n")
        assert "an older one" not in new and "`tb` = `/opt/venv/bin/python .claude/board/tb.py`" in new

    def test_an_existing_file_keeps_every_line(self, project, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        (home / "CLAUDE.md").write_text("# My expert\n\nOld rules.", encoding="utf-8")
        report = build.expert_home(project, "Expert", home, tmp_path / "clone")
        assert "generated block added at the end of the existing file" in report
        text = (home / "CLAUDE.md").read_text(encoding="utf-8")
        assert text.startswith("# My expert\n\nOld rules.\n\n<!-- harness:expert begin")
        assert "(expert session)" not in text                       # no second skeleton

    def test_a_python_of_the_main_checkout_is_named_by_its_full_path(self, tmp_path):
        answers = self.answers()
        answers["python"] = "venv/bin/python"
        project = tmp_path / "project"
        build.build(answers, project)
        build.expert_home(project, "Expert", tmp_path / "home", tmp_path / "clone")
        text = (tmp_path / "home/CLAUDE.md").read_text(encoding="utf-8")
        assert f"`tb` = `{project.as_posix()}/venv/bin/python .claude/board/tb.py`" in text

    def test_refusals(self, project, tmp_path):
        home, clone = tmp_path / "home", tmp_path / "clone"
        for args, message in (
                ((tmp_path / "nothing", "Expert", home, clone), "no .claude folder"),
                ((project, "Nobody", home, clone), r"Nobody is not one of the experts .*\(Expert, Legal\)"),
                ((project, "Expert", project / "AI/home", clone), "lies in the project's checkout"),
                ((project, "Expert", clone / "home", clone), "lies in the expert's checkout"),
                ((project, "Expert", tmp_path, clone), "the project's checkout .* lies in the home"),
                ((project, "Expert", home, home / "clone"), "the expert's checkout .* lies in the home"),
                ((project, "Expert", home, project / "clone"), "must be a folder of its own"),
                ((project, "Expert", home, clone, tmp_path / "none.json"), "none.json not found")):
            with pytest.raises(build.BuildError, match=message):
                build.expert_home(*args)
        assert not home.exists()
        path = tmp_path / "two" / "CLAUDE.md"
        path.parent.mkdir()
        block = "<!-- harness:expert begin -->\nx\n<!-- harness:expert end -->\n"
        path.write_text(block + block, encoding="utf-8")
        with pytest.raises(build.BuildError, match="more than one generated block"):
            build.expert_home(project, "Expert", path.parent, clone)

    def test_an_expert_is_added_through_the_upgrade_then_gets_its_home(self, tmp_path):
        project, home, clone = tmp_path / "project", tmp_path / "home", tmp_path / "clone"
        build.build(build.example_answers("git"), project)
        answers = json.loads((project / build.ANSWERS).read_text(encoding="utf-8"))
        answers["experts"] = [dict(EXPERTS[0])]
        (project / build.ANSWERS).write_text(json.dumps(answers), encoding="utf-8")
        with pytest.raises(build.BuildError, match="Expert is not in the people of .* run the upgrade"):
            build.expert_home(project, "Expert", home, clone)
        report = build.upgrade(project, apply=True)
        assert TestUpgrade.group(report, "add") == [".claude/skills/expert-ask/SKILL.md"]
        assert ".claude/board/board.json" in TestUpgrade.group(report, "replace")
        assert "AI/Methodology.md" in TestUpgrade.group(report, "replace")
        assert TestUpgrade.group(report, "own") == ["AI/SupervisorHandover.md"]
        assert not TestUpgrade.group(report, "merge")
        script = Path(build.__file__)
        done = subprocess.run([sys.executable, str(script), "--expert", "Expert", "--project", str(project),
                               "--home", str(home), "--clone", str(clone)], capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        assert "CLAUDE.md: written" in done.stdout and (home / "CLAUDE.md").is_file()
        done = subprocess.run([sys.executable, str(script), "--expert", "Expert", "--project", str(project)],
                              capture_output=True, text=True)
        assert done.returncode == 2 and "--expert needs --project, --home and --clone" in done.stderr


def _frontmatter(path: Path) -> dict:
    lines = path.read_text(encoding="utf-8").split("\n---\n")[0].splitlines()[1:]
    return dict(line.split(": ", 1) for line in lines)


def test_tool_lists_and_agent_window_defaults(tmp_path):
    out = tmp_path / "out"
    build.build(build.example_answers("git"), out)
    settings = json.loads((out / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert settings["permissions"]["deny"] == ["Artifact"] and settings["autoCompactWindow"] == 300000
    agents = out / ".claude" / "agents"
    for name in ("executor", "executor-light"):
        front = _frontmatter(agents / f"{name}.md")
        assert front["disallowedTools"] == "mcp__ccd_turn, mcp__ccd_session, mcp__visualize"
        assert front["autoCompactWindow"] == "300000" and "tools" not in front
    for name in ("reviewer", "researcher", "analyst"):
        front = _frontmatter(agents / f"{name}.md")
        assert front["autoCompactWindow"] == "300000" and "disallowedTools" not in front and "tools" in front
    assert "takes `Artifact` out of every session" in (out / "AI" / "Methodology.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("deny, executor_deny", [([], []), (["Artifact", "mcp__docs"], []), ([], ["Agent"])])
def test_tool_lists_and_agent_window_answers(tmp_path, deny, executor_deny):
    answers = build.example_answers("svn")
    answers.update({"compact_window": 180000, "agent_compact_window": 120000,
                    "deny_tools": deny, "executor_deny_tools": executor_deny})
    out = tmp_path / "out"
    build.build(answers, out)
    settings = json.loads((out / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert settings["permissions"]["deny"] == deny and settings["autoCompactWindow"] == 180000
    front = _frontmatter(out / ".claude" / "agents" / "executor.md")
    assert front.get("disallowedTools") == (", ".join(executor_deny) or None)
    assert front["autoCompactWindow"] == "120000"
    assert _frontmatter(out / ".claude" / "agents" / "reviewer.md")["autoCompactWindow"] == "120000"
    methodology = (out / "AI" / "Methodology.md").read_text(encoding="utf-8")
    assert "180k tokens" in methodology and "120k tokens" in methodology
    assert ("both empty here" in methodology) == (not deny and not executor_deny)


def test_agent_window_is_capped_at_the_session_window(tmp_path):
    answers = build.example_answers("git")
    answers.update({"compact_window": 120000})  # an older answers file: agent_compact_window takes its default
    ctx = build.context(answers)
    assert ctx["agent_compact_window"] == 120000 and ctx["agent_window_k"] == "120k"
    answers["deny_tools"] = ["Bash(git push)"]
    with pytest.raises(build.BuildError, match="deny_tools: every entry must match"):
        build.validate(answers)


def test_cli_questions_and_example():
    script = Path(__file__).resolve().parents[1] / "build.py"
    out = subprocess.run([sys.executable, str(script), "--questions"], capture_output=True, text=True, check=True)
    assert json.loads(out.stdout)[0]["id"] == "project_name"
    out = subprocess.run([sys.executable, str(script), "--example", "svn"], capture_output=True, text=True,
                         check=True)
    assert json.loads(out.stdout)["vcs"] == "svn"
