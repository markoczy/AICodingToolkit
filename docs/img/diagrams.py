"""
The diagrams of the documentation (README.md and docs/). Run `python docs/img/diagrams.py` to write the SVG
files next to this script; edit the diagrams here, not in the SVG files. Standard library only.

Every diagram paints its own background and switches to a dark palette with the viewer's colour scheme, so it
is readable on a light and on a dark page.
"""
import os
from xml.sax.saxutils import escape

HERE = os.path.dirname(os.path.abspath(__file__))

# kind -> (light fill, light line, dark fill, dark line)
KINDS = {
    "human": ("#fff8c5", "#d4a72c", "#3b2e00", "#bb8009"),
    "sup": ("#ddf4ff", "#54aeff", "#0c2d6b", "#388bfd"),
    "agent": ("#dafbe1", "#4ac26b", "#12261e", "#2ea043"),
    "files": ("#f6f8fa", "#afb8c1", "#161b22", "#484f58"),
    "expert": ("#fbefff", "#c297ff", "#2a1a45", "#8957e5"),
    "repo": ("#fff1e5", "#fb8f44", "#3d1e00", "#bd561d"),
    "frame": ("#ffffff", "#d0d7de", "#0d1117", "#30363d"),
}
FONT = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"


def style() -> str:
    light = "".join(f"--{k}-bg:{v[0]};--{k}-line:{v[1]};" for k, v in KINDS.items())
    dark = "".join(f"--{k}-bg:{v[2]};--{k}-line:{v[3]};" for k, v in KINDS.items())
    boxes = "".join(f".{k}{{fill:var(--{k}-bg);stroke:var(--{k}-line)}}" for k in KINDS)
    return (
        f"svg{{--bg:#ffffff;--ink:#1f2328;--muted:#57606a;--line:#6e7781;{light}}}"
        f"@media (prefers-color-scheme: dark){{svg{{--bg:#0d1117;--ink:#e6edf3;--muted:#9198a1;--line:#8b949e;{dark}}}}}"
        f"text{{font-family:{FONT};fill:var(--ink)}}"
        ".bg{fill:var(--bg)}.box{stroke-width:1.5}.dashed{stroke-dasharray:6 4}"
        ".t{font-size:14px;font-weight:600}.ts{font-size:12.5px;font-weight:600}.s{font-size:12px;fill:var(--muted)}.b{font-size:12px}"
        ".h{font-size:13px;font-weight:600;fill:var(--muted);letter-spacing:.04em}"
        ".l{font-size:11.5px;paint-order:stroke;stroke:var(--bg);stroke-width:4px;stroke-linejoin:round}"
        ".a{fill:none;stroke:var(--line);stroke-width:1.5}.head{fill:var(--line)}"
        ".ah{fill:none;stroke:var(--human-line);stroke-width:2}.headh{fill:var(--human-line)}"
        ".band{fill:var(--human-bg);opacity:.55}.life{stroke:var(--line);stroke-width:1;stroke-dasharray:3 4}"
        f"{boxes}"
    )


class Diagram:
    def __init__(self, width: int, height: int, title: str):
        self.width, self.height, self.title = width, height, title
        self.items: list[str] = []

    def add(self, markup: str) -> None:
        self.items.append(markup)

    def text(self, x, y, text, cls="b", anchor="start") -> None:
        self.add(f'<text x="{x}" y="{y}" class="{cls}" text-anchor="{anchor}">{escape(text)}</text>')

    def box(self, x, y, w, h, kind, title=None, lines=(), dashed=False, center=False, radius=8) -> None:
        """A rounded box with a bold title and small lines below it (left aligned, or centred)."""
        extra = " dashed" if dashed else ""
        self.add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{radius}" class="box {kind}{extra}"/>')
        tx, anchor = (x + w / 2, "middle") if center else (x + 12, "start")
        ty = y + 22
        if title:
            self.text(tx, ty, title, "t", anchor)
            ty += 19
        for line in lines:
            self.text(tx, ty, line, "s", anchor)
            ty += 16

    def arrow(self, points, label=None, at=None, dashed=False, both=False, human=False, anchor="middle") -> None:
        """A line through points with an arrow head at its end (and its start with both); label at `at`."""
        cls, head = ("ah", "headh") if human else ("a", "head")
        path = " ".join(f"{x},{y}" for x, y in points)
        start = f' marker-start="url(#{head}-start)"' if both else ""
        dash = " dashed" if dashed else ""
        self.add(f'<polyline points="{path}" class="{cls}{dash}" marker-end="url(#{head})"{start}/>')
        if label:
            x, y = at
            for i, line in enumerate(label.split("\n")):
                self.text(x, y + 14 * i, line, "l", anchor)

    def svg(self) -> str:
        markers = ""
        for head in ("head", "headh"):
            markers += (f'<marker id="{head}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="9" markerHeight="9" markerUnits="userSpaceOnUse" '
                        f'orient="auto"><path d="M0,0 L10,5 L0,10 z" class="{head}"/></marker>'
                        f'<marker id="{head}-start" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="9" '
                        f'markerHeight="9" markerUnits="userSpaceOnUse" orient="auto"><path d="M10,0 L0,5 L10,10 z" class="{head}"/></marker>')
        body = "\n".join(self.items)
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.width} {self.height}" '
                f'width="{self.width}" height="{self.height}" role="img" aria-label="{escape(self.title)}">\n'
                f'<title>{escape(self.title)}</title>\n<style>{style()}</style>\n<defs>{markers}</defs>\n'
                f'<rect width="{self.width}" height="{self.height}" rx="10" class="bg"/>\n{body}\n</svg>\n')


def overview() -> Diagram:
    d = Diagram(980, 590, "The harness at a glance: the user, the supervisor session, the task board, the agents, "
                          "the code and an optional expert")
    d.box(350, 24, 250, 104, "expert", "Expert (optional)",
          ["independent session, own sources", "answers its domain's questions", "on the board, under its name"],
          dashed=True)
    d.box(30, 196, 190, 124, "human", "You",
          ["set goals and priorities", "answer questions (a) (b) (c)", "approve plans and task starts",
           "decide judgment calls"])
    d.box(350, 186, 250, 144, "sup", "Supervisor session",
          ["long-lived main Claude session", "keeps the big picture", "runs the board, writes briefs",
           "records every result", "lands, deploys and verifies"])
    d.box(30, 400, 190, 110, "files", "Web board",
          ["tb serve, in your browser", "one column per state", "answer, add a note,", "wake the supervisor"])
    d.box(350, 400, 250, 150, "files", "Task board (files)",
          ["AI/Tasks/<state>/T012-….md", "one file per task, the folder", "is its state; questions, answers,",
           "decisions and log inside", "AI/SupervisorHandover.md", "AI/Plans/"])
    d.add('<rect x="700" y="24" width="252" height="306" rx="10" class="box frame"/>')
    d.text(716, 46, "AGENTS: SHORT-LIVED, ONE BRIEF", "h")
    d.box(716, 58, 220, 62, "agent", "executor / executor-light",
          ["one task, own branch and worktree"])
    d.box(716, 128, 220, 62, "agent", "reviewer", ["checks the pull request, verdict"])
    d.box(716, 198, 220, 56, "agent", "researcher", ["reads, returns a sourced summary"])
    d.box(716, 262, 220, 56, "agent", "analyst (optional)", ["computes on a read-only data copy"])
    d.box(700, 400, 252, 150, "repo", "Code",
          ["one branch per task", "pull request (git) or branch at a", "revision (svn)", "reaches the main line only",
           "through review and landing"])
    d.arrow([(220, 232), (350, 232)], "chat", (285, 224))
    d.arrow([(350, 284), (220, 284)], "decisions needed,\nwhat landed", (285, 302))
    d.arrow([(125, 320), (125, 400)], "browser", (130, 364), anchor="start")
    d.arrow([(220, 455), (350, 455)], "answers, notes", (285, 447))
    d.arrow([(420, 400), (420, 330)], "watcher\nwakes", (414, 362), anchor="end")
    d.arrow([(530, 330), (530, 400)], "tb writes", (536, 369), anchor="start")
    d.arrow([(600, 222), (700, 222)], "brief", (650, 214))
    d.arrow([(700, 294), (600, 294)], "short result", (650, 286))
    d.arrow([(826, 330), (826, 400)], "branch, pull request", (832, 369), anchor="start")
    d.arrow([(600, 318), (650, 318), (650, 475), (700, 475)], "lands", (656, 440), anchor="start")
    d.arrow([(475, 128), (475, 186)], "asked and answered on the board", (481, 161), both=True, anchor="start")
    return d


def toolkit() -> Diagram:
    d = Diagram(980, 350, "Using the toolkit: answer the questions, build the harness, unzip it into the project, "
                          "update it later")
    d.box(20, 60, 190, 120, "files", "The toolkit",
          ["template/  the harness", "build/     builder, questions", "expert/    an expert's home",
           "skills for setup and update"])
    d.box(310, 60, 160, 120, "human", "Your answers",
          ["harness-answers.json", "git or svn, one or more", "people, review, testing,", "deploy target, ..."])
    d.box(560, 60, 165, 120, "files", "<project>-harness.zip",
          ["only what the answers", "ask for, in your", "version control's", "vocabulary"])
    d.box(810, 60, 150, 120, "sup", "Your project",
          ["CLAUDE.md", "AI/  rules, tasks, plans", ".claude/  agents, skills,", "hooks, board tool"])
    d.arrow([(210, 120), (310, 120)], "/harness-setup\nasks", (260, 96))
    d.arrow([(470, 120), (560, 120)], "build.py", (515, 110))
    d.arrow([(725, 120), (810, 120)], "unzip,\nSETUP.md", (768, 96))
    d.text(885, 46, "first session: /supervisor", "b", "middle")
    d.arrow([(125, 180), (125, 250), (850, 250), (850, 180)],
            "/harness-update: a new toolkit version replaces the files the project never edited and offers a merge "
            "for the edited ones", (482, 242))
    d.arrow([(70, 180), (70, 306), (925, 306), (925, 180)],
            "/make-expert: adds an expert session to a running project (its home folder and its own checkout)",
            (492, 298))
    return d


def task_flow() -> Diagram:
    d = Diagram(980, 480, "The task states: from an idea in 00-Conception to 07-Done, with the points where a person "
                          "decides")
    states = [("00", "Conception", ["an idea or", "problem,", "written down"], "—"),
              ("01", "Refinement", ["approach, scope,", "acceptance,", "questions, plan"], "supervisor"),
              ("02", "Ready", ["approved,", "unblocked, waits", "for the start"], "—"),
              ("03", "Implementation", ["an executor", "works on the", "task's branch"], "executor"),
              ("04", "CodeReview", ["a reviewer checks", "the pull request", "and its impact"], "reviewer"),
              ("06", "Deploy", ["landed; deployed", "and checked on", "the target"], "supervisor"),
              ("07", "Done", ["finished and", "verified; agent", "tokens logged"], "—")]
    w, h, gap, x0, y = 124, 122, 12, 20, 96
    low = y + h
    xs = {}
    for i, (number, name, lines, waits) in enumerate(states):
        x = x0 + i * (w + gap)
        xs[number] = x
        kind = {"03": "agent", "04": "agent", "07": "repo"}.get(number, "files")
        d.box(x, y, w, h, kind)
        d.text(x + w / 2, y + 22, f"{number} {name}", "ts", "middle")
        for j, line in enumerate(lines):
            d.text(x + w / 2, y + 44 + 16 * j, line, "s", "middle")
        d.text(x + w / 2, y + 108, f"waits on: {waits}", "s", "middle")
        if i:
            d.arrow([(x - gap, y + 50), (x, y + 50)], human=number in ("02", "03"))
    gates = [(xs["02"] - gap / 2, "you approve the", "approach (and plan)"), (xs["03"] - gap / 2, "you say", "\"start\"")]
    for x, first, second in gates:
        d.add(f'<rect x="{x - 62}" y="30" width="124" height="40" rx="20" class="box human"/>')
        d.text(x, 47, first, "b", "middle")
        d.text(x, 62, second, "b", "middle")
        d.add(f'<line x1="{x}" y1="70" x2="{x}" y2="{y + 42}" class="ah dashed"/>')
    x = xs["06"] - gap / 2
    d.text(x, 47, "reviewer approves,", "s", "middle")
    d.text(x, 62, "supervisor lands", "s", "middle")
    d.add(f'<line x1="{x}" y1="70" x2="{x}" y2="{y + 42}" class="a dashed"/>')
    # back from review to implementation
    d.arrow([(xs["04"] + 30, low), (xs["04"] + 30, low + 24), (xs["03"] + 94, low + 24), (xs["03"] + 94, low)],
            "changes needed", (xs["03"] + w + gap / 2, low + 42))
    # 05 and 08
    ux, uy = xs["03"] + 40, 340
    d.box(ux, uy, 200, 104, "human")
    d.text(ux + 100, uy + 22, "05 UserReview", "ts", "middle")
    for j, line in enumerate(["a decision that came up,", "or a check of the result", "(optional detour)"]):
        d.text(ux + 100, uy + 44 + 16 * j, line, "s", "middle")
    d.text(ux + 100, uy + 94, "waits on: you", "s", "middle")
    d.arrow([(xs["03"] + 20, low), (xs["03"] + 20, uy + 50), (ux, uy + 50)], dashed=True, both=True, human=True)
    d.arrow([(xs["04"] + 76, low), (xs["04"] + 76, uy)], dashed=True, human=True)
    d.arrow([(ux + 200, uy + 50), (xs["06"] + 44, uy + 50), (xs["06"] + 44, low)],
            "after your answer: on to 06 or 07,\nor back to 03 for a fix round", (ux + 214, uy + 72), dashed=True,
            human=True, anchor="start")
    d.box(xs["00"], uy, 220, 104, "files")
    d.text(xs["00"] + 110, uy + 22, "08 Dropped", "ts", "middle")
    for j, line in enumerate(["rejected, duplicate or obsolete;", "the reason is in the log", "(from any state before 07)"]):
        d.text(xs["00"] + 110, uy + 44 + 16 * j, line, "s", "middle")
    d.arrow([(xs["00"] + 62, low), (xs["00"] + 62, uy)], dashed=True)
    d.text(490, uy + 128, "Shorter paths: a research task goes 03 → 07 (no branch, review or deploy) · nothing to deploy: "
                          "straight to 07 · without code review: 03 lands", "s", "middle")
    return d


def human_loop() -> Diagram:
    d = Diagram(980, 720, "One task from idea to done: the messages between you, the supervisor, the executor and "
                          "the reviewer, with the points where you decide")
    lanes = [("You", 120, "human"), ("Supervisor", 400, "sup"), ("Executor", 660, "agent"), ("Reviewer", 870, "agent")]
    x_of = {name: x for name, x, _ in lanes}
    top, bottom = 70, 700
    for name, x, kind in lanes:
        d.add(f'<line x1="{x}" y1="{top}" x2="{x}" y2="{bottom}" class="life"/>')
        d.box(x - 75, 24, 150, 36, kind, None, [], center=True)
        d.text(x, 47, name, "t", "middle")
    d.text(960, 47, "STATE", "h", "end")
    y = [108]

    def message(src, dst, label, human=False, state=None):
        x1, x2 = x_of[src], x_of[dst]
        d.arrow([(x1, y[0]), (x2, y[0])], label, ((x1 + x2) / 2, y[0] - 7), human=human)
        if state:
            d.text(960, y[0] + 4, state, "h", "end")
        y[0] += 44

    def gate(label):
        d.add(f'<rect x="20" y="{y[0] - 30}" width="940" height="44" rx="6" class="band"/>')
        d.text(30, y[0] - 13, "YOU DECIDE", "h")
        d.text(30, y[0] + 3, label, "s")

    def note(who, label):
        x = x_of[who]
        d.add(f'<rect x="{x - 150}" y="{y[0] - 20}" width="300" height="26" rx="13" class="box files"/>')
        d.text(x, y[0] - 2, label, "b", "middle")
        y[0] += 44

    message("You", "Supervisor", "an idea or a problem, in chat", state="00")
    note("Supervisor", "records the task, works out the approach")
    message("Supervisor", "You", "questions with options (a) (b) (c), in the task file", state="01")
    gate("the approach")
    message("You", "Supervisor", "\"a\", in chat or on the web board", human=True)
    message("Supervisor", "Executor", "write the plan (non-trivial work only)")
    message("Executor", "Supervisor", "the plan: design, impact, effort")
    gate("the plan")
    message("You", "Supervisor", "\"approved\"", human=True, state="02")
    gate("the start")
    message("You", "Supervisor", "\"start\"", human=True)
    message("Supervisor", "Executor", "brief: task, plan, decisions, what done looks like", state="03")
    message("Executor", "Supervisor", "pull request, short message, report file")
    message("Supervisor", "Reviewer", "review this pull request", state="04")
    message("Reviewer", "Supervisor", "approve · changes needed (back to the executor) · needs decision (to you, 05)")
    note("Supervisor", "merges, deploys, checks the acceptance")
    d.text(960, y[0] - 44 + 4, "06", "h", "end")
    message("Supervisor", "You", "what landed, its impact, anything you must do", state="07")
    return d


def deployment() -> Diagram:
    d = Diagram(980, 640, "Where the sessions run: the supervisor, coordinators and experts each on their own "
                          "checkout, possibly on different machines, with the repository as the only channel")

    def machine(x, y, w, h, label):
        d.add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" class="box frame"/>')
        d.text(x + 14, y + 22, label, "h")

    machine(20, 20, 320, 400, "THE SUPERVISOR'S MACHINE")
    d.box(36, 54, 288, 96, "sup", "Supervisor session",
          ["in the main checkout, on the main line", "the only one that starts code agents,", "lands and deploys"])
    d.box(36, 160, 288, 78, "agent", "Agents",
          ["each in its own worktree or working copy,", "on its task's branch"])
    d.box(36, 248, 288, 78, "files", "Web board",
          ["127.0.0.1:<port>; other machines only", "with allowed_hosts in local.json"])
    d.box(36, 336, 288, 70, "human", "You", ["chat with the supervisor, browser on the board"])

    d.box(420, 150, 140, 220, "repo", "The repository",
          ["git remote or", "svn server", "", "carries, on the", "main line:", "code, task files,", "plans, handover,",
           "each expert's", "folder"])
    d.text(490, 394, "the only channel", "s", "middle")
    d.text(490, 410, "between the sessions", "s", "middle")

    machine(640, 20, 320, 240, "EXPERT'S MACHINE (CAN BE ISOLATED)")
    d.box(656, 54, 288, 96, "expert", "Expert session",
          ["in its home folder, outside every checkout:", "its own CLAUDE.md, its sources (never", "committed), its notes"])
    d.box(656, 160, 288, 86, "files", "The expert's own checkout",
          ["writes only its answers (tb answer) and", "its folder: briefs, Facts.md, Traps.md", "watcher: tb watch --for <expert>"])

    machine(640, 280, 320, 140, "ANOTHER DEVELOPER'S MACHINE")
    d.box(656, 314, 288, 92, "sup", "Coordinator session",
          ["own checkout, own web board and watcher", "creates and refines the dev's tasks, up to", "02-Ready; no code agents"])

    d.arrow([(340, 200), (420, 200)], "commit,\nupdate", (380, 172), both=True)
    d.arrow([(640, 200), (560, 200)], "answers,\nbriefs", (600, 172), both=True)
    d.arrow([(640, 340), (560, 340)], "task\nfiles", (600, 312), both=True)

    d.add('<rect x="20" y="440" width="940" height="180" rx="10" class="box frame dashed"/>')
    d.text(34, 462, "STAYS ON ITS MACHINE: NEVER IN THE REPOSITORY", "h")
    d.box(36, 476, 290, 128, "files", "Supervisor's machine",
          ["AI/Temp/: agent reports, plan drafts", ".claude/board/local.json: who works", "here, role, allowed hosts",
           "credentials, deployment notes", "the context of each session"])
    d.box(345, 476, 290, 128, "expert", "Expert's machine",
          ["the expert's sources and notes", "(sensitive domain documents, data)", "the expert's CLAUDE.md",
           "", "only what it writes into an answer or", "its folder leaves the machine"])
    d.box(654, 476, 290, 128, "human", "Your responsibility today",
          ["a file that must cross machines", "outside the repository (a report for an", "expert, a private document) is moved",
           "by you; the harness has no channel", "for that yet"])
    return d


def context() -> Diagram:
    d = Diagram(980, 520, "Context management: the supervisor's context is disposable because the live state is "
                          "on disk and a hook puts it back")
    d.box(30, 60, 270, 190, "sup", "Supervisor's context",
          ["the conversation, tool output,", "agent results", "", "re-read in full at every turn, so its", "size is the main cost",
           "", "lost at a compaction, a /clear", "or a new session"])
    d.text(660, 44, "ON DISK, VERSIONED: THE REAL MEMORY", "h", "middle")
    d.box(520, 60, 280, 84, "files", "AI/SupervisorHandover.md",
          ["live state only: running tasks, agents,", "open decisions, notes; rewritten at", "every step, a screen or two"])
    d.box(520, 156, 280, 84, "files", "Task files",
          ["the memory of each task: questions,", "answers, decisions, log; an answered", "question is never asked twice"])
    d.box(520, 252, 280, 68, "files", "Report files (not versioned)",
          ["an agent's details go here; only its short", "final message enters the context"])
    d.arrow([(300, 100), (520, 100)], "updated at every step", (410, 92))
    d.arrow([(300, 196), (520, 196)], "every result, at once (tb)", (410, 188))
    d.arrow([(520, 286), (300, 232)], "opened only for a detail", (404, 280), dashed=True)

    d.box(30, 350, 270, 110, "human", "Compaction, /clear, new session",
          ["the window is full (300k by default),", "the session sat idle, or a task", "landed and nothing is running;",
           "the summary keeps almost nothing"])
    d.box(520, 350, 280, 110, "agent", "Reload hook (SessionStart)",
          ["prints the supervisor skill and the", "handover back into the context,", "within a size budget;",
           "the supervisor carries on"])
    d.arrow([(165, 250), (165, 350)], "context lost", (171, 304), anchor="start")
    d.arrow([(300, 405), (520, 405)], "fires", (410, 397))
    d.arrow([(840, 100), (880, 100), (880, 405), (800, 405)], "reads", (886, 256), anchor="start")
    d.add('<polyline points="800,100 840,100" class="a"/>')
    d.arrow([(660, 460), (660, 490), (14, 490), (14, 150), (30, 150)], "role and live state are back", (380, 482))
    return d


DIAGRAMS = {"overview": overview, "toolkit": toolkit, "task-flow": task_flow, "human-loop": human_loop,
            "deployment": deployment, "context": context}


def main() -> None:
    for name, make in DIAGRAMS.items():
        with open(os.path.join(HERE, f"{name}.svg"), "w", encoding="utf-8", newline="\n") as f:
            f.write(make().svg())
        print(f"docs/img/{name}.svg")


if __name__ == "__main__":
    main()
