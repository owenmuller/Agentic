"""The import topology, in one place.

This file is the whole answer to "what is allowed to depend on what". It used to be
three ``FORBIDDEN_IMPORTS`` tuples in three test files, each phrased as a denial and
each knowing only about its own package — which meant adding a package meant
remembering all three, and no single place said what the architecture was. Denials
also age badly: a tuple listing what ``sizing`` must not import says nothing about the
packages that did not exist when it was written.

So the map below is an allow-list, and it is exhaustive. An edge that is not in it is
an error, a package that is not in it is an error, and a package added to ``src/``
without a decision about what it may reach fails ``test_the_map_covers_every_package``
rather than quietly inheriting permission.

Reading the map
---------------
An entry may name a package (``"risk_gate"`` — any module in it) or one module
(``"research.reports"`` — that module and nothing else beside it). The narrow form is
doing real work: ``sizing`` is allowed the ``ResearchReport`` type and is *not*
allowed the research client, so it can name what it takes as input without acquiring a
network dependency in the process.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"

#: Roots that mean "this module can talk to the outside world". A package that must be
#: deterministic is defined by not being able to reach any of them.
NETWORK_ROOTS = frozenset({"anthropic", "httpx", "openai", "requests", "urllib3"})


@dataclass(frozen=True)
class Rules:
    """What one package may reach."""

    #: First-party packages or modules it may import.
    may_import: frozenset[str] = field(default_factory=frozenset)
    #: Whether it may import a client that does I/O over a network.
    may_reach_network: bool = False
    #: Why the boundary is where it is. Read by nobody; written for the next person.
    because: str = ""


TOPOLOGY: dict[str, Rules] = {
    # CONSTRAINT #3: deterministic Python, no LLM calls, no bypass path. It imports
    # nothing first-party at all, which is what makes "the gate cannot be talked into
    # anything" structural: there is no module it shares with the layers that read
    # untrusted content, and no client in it that could call a model.
    "risk_gate": Rules(
        because="deterministic and self-contained; Constraint #3",
    ),
    # CONSTRAINT #5: signals are data, not commands. A scanner's entire vocabulary is
    # "a Signal was observed". It cannot size, price, approve or send anything, so no
    # amount of persuasive content in a post can produce a trade from here.
    #
    # Network access granted 2026-08-18 for the production fetchers (EDGAR first):
    # ingestion IS this package's job, and the isolation that matters is the
    # first-party one above, which is unchanged — a fetcher can pull anything it
    # likes off the wire and still has no vocabulary but "a Signal was observed".
    "signals": Rules(
        may_reach_network=True,
        because="untrusted content enters here; it must not reach trading machinery",
    ),
    # Sizing takes an integer and a direction from a report. `research.reports` is a
    # module of data classes — importing it brings no client and no network with it,
    # which the narrow form of the entry is what pins down.
    "sizing": Rules(
        may_import=frozenset({"research.reports", "risk_gate.limits", "risk_gate.state"}),
        because="deterministic; reads a report type, never a research client",
    ),
    # The adapter takes an ApprovedOrder and nothing else, so it needs the gate's types.
    # The options chain source produces quotes the deterministic selector
    # consumes — but through a structural type (a Protocol in sizing.selection),
    # not an import in either direction. The DAG stays a DAG.
    "execution": Rules(
        may_import=frozenset({"risk_gate"}),
        may_reach_network=True,
        because="talks to a broker; accepts only gate-approved orders",
    ),
    # Research reads signals and calls a model. `execution.environment` is permitted for
    # one narrow reason: the Anthropic client reads ANTHROPIC_API_KEY through the same
    # .env loader the broker adapter uses. It never touches the adapter itself.
    # Covers both passes — entry scoring and the exit thesis review. The review's
    # verdict is a two-member enum (hold/close); neither pass can size, approve, or
    # send anything, and the exit orders a close verdict leads to are built and
    # gated in the orchestrator, not here.
    "research": Rules(
        may_import=frozenset({"signals", "execution.environment"}),
        may_reach_network=True,
        because="scores signals and reviews open positions; cannot size or approve anything",
    ),
    # Audit has to describe everything, so it reads types from everywhere. It is read
    # *by* nothing except the orchestrator — see test_only_the_orchestrator_imports_audit.
    "audit": Rules(
        may_import=frozenset(
            {
                "signals",
                "research.reports",
                "sizing.engine",
                "sizing.selection",
                "risk_gate.gate",
                "risk_gate.rejections",
            }
        ),
        because="describes every stage; observes, never participates",
    ),
    # OBSERVATION ONLY (ruling 2026-08-31). The earnings shadow logger watches
    # scheduled catalysts and records what the options market charged against what
    # actually happened. "It places nothing" is structural here, not a promise: it
    # may reach market data and the .env loader by the narrow form, and there is no
    # edge from it to risk_gate, sizing, execution.base or the orchestrator, so
    # there is no module in it through which an order could be built or sent. It
    # cannot reach research either — every number it writes is arithmetic.
    "earnings": Rules(
        may_import=frozenset(
            {
                # its data-gap card (global rule 2026-10-15): cards and transports, no order path
                "execution.alerts",
                "execution.environment",
                "execution.market_data",
                "execution.options_data",
            }
        ),
        may_reach_network=True,
        because="observes scheduled catalysts; has no order path and no LLM",
    ),
    # COUNTERFACTUAL SCOREBOARD (ruling 2026-09-01). Forward returns for every
    # signal that entered the funnel, computed from daily bars and cached. It
    # reads the frozen record TYPES (audit.records — data classes with no write
    # path, never the log class) and the signals package for the same ticker
    # extraction the scanners run. Deliberately OFFLINE: bars arrive as a
    # callable handed in by the orchestrator, so there is no client in here and
    # no way to fetch anything it was not given.
    "forward": Rules(
        may_import=frozenset({"audit.records", "signals"}),
        because="scores the funnel's counterfactuals; observes, never participates",
    ),
    # The one package permitted to touch more than its neighbours. Its whole job is the
    # seam between the others, and it is the only importer of audit anywhere.
    "orchestrator": Rules(
        may_import=frozenset(
            {"audit", "execution", "forward", "learning", "momentum", "research", "risk_gate", "signals", "sizing"}
        ),
        because="the loop; the single place the stages are wired together",
    ),
    # THE PAPER LAB (PAPER PUSH, human ruling 2026-10-09 late): separate paper
    # accounts. It reaches a broker only through the gate and the adapter, and
    # imports NOTHING of the main book's machinery (orchestrator, audit, research,
    # signals) - and nothing imports it - so the main book is untouched by
    # construction. An LLM-driven lab sleeve will need its own ruling here.
    #
    # 2b, the AI trader (ruling 2026-10-10, item 5): the lab may also reach the
    # main book's research CLIENT and its config - the live-validated request
    # path, reused rather than duplicated (CLAUDE.md § LLM Request-Path
    # Changes) - and nothing else of research: no prompts, no passes, no signals.
    # THE MOMENTUM BOOK (human rulings 2026-10-13): one rules package for the
    # sanity backtest, the main book's momentum sleeve and the shadows. Its
    # rules and engine are pure; its feeds read Alpaca bars and SEC filings,
    # so it may reach the network - but it imports nothing of the trading
    # machinery: it proposes target weights, the orchestrator and the gate act.
    # THE LEARNING LOOP (global rule, human ruling 2026-10-14): pure - the
    # orchestrator, the only importer of the audit log, hands it resolved cases.
    "learning": Rules(
        may_import=frozenset(),
        because="journal, vocabulary and pattern mining over resolved cases; reads nothing on its own",
    ),
    "momentum": Rules(
        may_import=frozenset({"execution.environment", "execution.market_data"}),
        may_reach_network=True,
        because="pure momentum rules plus read-only data feeds; never the gate, the broker or the audit log",
    ),
    "lab": Rules(
        may_import=frozenset({"execution", "risk_gate", "research.client", "research.config"}),
        # lab.llm builds the SDK client with the lab's own timeout (2026-10-10)
        may_reach_network=True,
        because="separate paper accounts: the gate, the adapter and the research client; nothing else of the main book",
    ),
    # THE READ-ONLY DASHBOARD (human ruling 2026-12-09). Its FEED reads what the
    # Friday board reads (lab.scoreboard_run, the adapter's history, positions and
    # asset names, daily bars) and the learning loop's files; its WEB imports no
    # broker at all (fenced in tests/test_dashboard.py). It reads the audit log as
    # a file, never through the audit package, and nothing imports the dashboard.
    # It never reaches risk_gate.gate, the orchestrator, research or signals.
    "dashboard": Rules(
        may_import=frozenset({"lab", "learning", "execution", "risk_gate.limits",
                              # the feed's plain-English rewrite (overhaul decision 4): the production
                              # client's one forced-tool call; display only, fenced in test_trades_tab
                              "research.client", "research.config"}),
        because="a report for the human: reads ledgers, the board's sources and the units; places nothing",
    ),
    # PRODUCTION-DATA WRITE GUARD (ruling 2026-10-09, item 4). Every package
    # imports it so the guard is installed before any entry point can resolve a
    # data path; that is only safe because it imports NOTHING first-party and
    # nothing that reaches a network - a leaf every package may depend on
    # without acquiring anything (see UNIVERSAL below).
    "datasafety": Rules(
        because="the write guard; stdlib only, a leaf every package may import",
    ),
    # DATA HEALTH (global rule, human ruling 2026-10-15): an expected fetch that
    # comes back empty or fails raises a yellow card. Every fetcher reports
    # through it, so it is a leaf like the guard: stdlib only.
    "datahealth": Rules(
        because="the data-gap reporter; stdlib only, a leaf every package may import",
    ),
}

#: Leaves any package may import (each stated in TOPOLOGY with its own rules).
UNIVERSAL = frozenset({"datasafety", "datahealth"})


# ================================================================================
# The walk
# ================================================================================


def packages() -> list[str]:
    """Every package under ``src/``, by directory."""
    return sorted(
        path.parent.name for path in SRC.glob("*/__init__.py") if path.parent.is_dir()
    )


def imports_in(path: Path) -> list[tuple[int, str]]:
    """Every imported module name in one file, with its line number."""
    found: list[tuple[int, str]] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.extend((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.append((node.lineno, node.module))
    return found


def violations_for(package: str, rules: Rules) -> list[str]:
    """Every import in ``package`` that ``rules`` does not permit."""
    first_party = set(TOPOLOGY)
    offenders: list[str] = []
    for path in sorted((SRC / package).rglob("*.py")):
        for lineno, name in imports_in(path):
            root = name.split(".")[0]
            if root == package or root in UNIVERSAL:
                continue
            if root in first_party and not (
                name in rules.may_import or root in rules.may_import
            ):
                offenders.append(f"{package}/{path.name}:{lineno}: imports {name}")
            elif root in NETWORK_ROOTS and not rules.may_reach_network:
                offenders.append(
                    f"{package}/{path.name}:{lineno}: imports {name}, but {package} "
                    f"must stay offline"
                )
    return offenders


@pytest.mark.parametrize("package", sorted(TOPOLOGY))
def test_package_imports_only_what_the_map_allows(package):
    """One walk, every package, driven by the map above."""
    rules = TOPOLOGY[package]
    assert violations_for(package, rules) == [], (
        f"{package} reached outside its allowed edges. {rules.because}"
    )


def test_the_map_covers_every_package():
    """A new package under src/ needs a decision, not a default."""
    assert sorted(TOPOLOGY) == packages(), (
        "every package in src/ must appear in TOPOLOGY; a package with no entry has "
        "no stated boundary, which is how boundaries stop being real"
    )


def test_the_walk_would_catch_a_real_import(tmp_path):
    """A guard is only worth having if it fails on the thing it forbids."""
    package = tmp_path / "src" / "risk_gate"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "rogue.py").write_text(
        "import anthropic\nfrom research.client import LLMClient\n", encoding="utf-8"
    )

    global SRC
    original, SRC = SRC, tmp_path / "src"
    try:
        offenders = violations_for("risk_gate", TOPOLOGY["risk_gate"])
    finally:
        SRC = original

    assert len(offenders) == 2
    assert any("anthropic" in offender for offender in offenders)
    assert any("research.client" in offender for offender in offenders)


# ================================================================================
# The properties the map is there to hold
# ================================================================================


def test_the_risk_gate_is_deterministic_and_self_contained():
    """CONSTRAINT #3, as a test rather than a docstring.

    The gate imports no first-party package and no network client. That is stronger
    than "it makes no LLM calls today": there is no module it can reach from which one
    could be made, so adding one would mean adding an import, and adding that import
    fails here.
    """
    rules = TOPOLOGY["risk_gate"]
    assert rules.may_import == frozenset()
    assert rules.may_reach_network is False
    assert violations_for("risk_gate", rules) == []


def test_sizing_is_deterministic():
    """Same property, one layer out: no model client, no broker, no network."""
    rules = TOPOLOGY["sizing"]
    assert rules.may_reach_network is False
    assert "execution" not in rules.may_import
    # The narrow entry is the point: the report type, not the research package.
    assert "research" not in rules.may_import
    assert "research.reports" in rules.may_import


def test_signals_cannot_reach_execution_or_risk():
    """CONSTRAINT #5. A scanner can report what it saw and nothing else.

    Signals may reach the network — fetching feeds is its job — but no amount of
    fetched content can produce a trade, because the package cannot name the gate,
    the sizing table, or a broker.
    """
    assert TOPOLOGY["signals"].may_import == frozenset()


def test_only_the_orchestrator_imports_audit():
    """An audit trail other modules can call into is part of the machinery.

    The orchestrator is the exception because it is the thing being audited from the
    outside: it runs the stages and writes down what they did. Anything else holding
    the log could write its own version of events.
    """
    importers = {
        package
        for package, rules in TOPOLOGY.items()
        if "audit" in rules.may_import
    }
    assert importers == {"orchestrator"}
    # The narrow form is permitted exactly once: forward reads the frozen record
    # TYPES (audit.records — no AuditLog, no write path). A package that can only
    # see immutable data classes cannot write its own version of events.
    narrow = {
        package
        for package, rules in TOPOLOGY.items()
        if package != "orchestrator"
        and any(
            entry.split(".")[0] == "audit" and entry != "audit"
            for entry in rules.may_import
        )
    }
    assert narrow == {"forward"}
    assert TOPOLOGY["forward"].may_import & {"audit", "audit.log"} == frozenset()


#: The packages the loop wires together. ``earnings`` is deliberately not among
#: them: it observes, it is scheduled separately, and nothing in the trading path
#: reaches it or is reached by it (ruling 2026-08-31).
TRADING_PACKAGES = frozenset(
    {"audit", "execution", "research", "risk_gate", "signals", "sizing"}
)


def test_the_orchestrator_is_the_only_package_that_spans_the_trading_path():
    """"Permitted to touch more than its neighbours" is a privilege held exactly once."""
    spanning = {
        package
        for package, rules in TOPOLOGY.items()
        if TRADING_PACKAGES - {package}
        <= {entry.split(".")[0] for entry in rules.may_import}
    }
    assert spanning == {"orchestrator"}


def test_the_earnings_logger_is_isolated_from_the_trading_path():
    """The shadow logger cannot place an order, and this is why.

    It reaches market data and the .env loader and nothing else; no package
    reaches it. So there is no path from an observation to an order — not a
    discipline, a disconnection."""
    rules = TOPOLOGY["earnings"]
    reachable = {entry.split(".")[0] for entry in rules.may_import}
    assert reachable == {"execution"}
    # ...and only the market-data corner of it, plus the alert transport for
    # its data-gap card (2026-10-15): nothing that can submit anything.
    assert rules.may_import == frozenset(
        {"execution.alerts", "execution.environment", "execution.market_data", "execution.options_data"}
    )
    for package, other in TOPOLOGY.items():
        assert "earnings" not in {
            entry.split(".")[0] for entry in other.may_import
        }, f"{package} may import earnings; the logger must stay a leaf"


def test_the_forward_scoreboard_is_deterministic_and_read_only():
    """Forward returns argue; they must have no arms. No network client of its
    own (bars arrive as a callable), no research, no execution, no gate — a
    number computed here has no path to a size, a weight cap, or an order."""
    rules = TOPOLOGY["forward"]
    assert rules.may_reach_network is False
    roots = {entry.split(".")[0] for entry in rules.may_import}
    assert roots == {"audit", "signals"}


def test_nothing_imports_the_orchestrator():
    """The loop is a leaf. A package that could call back into it could start a trade."""
    for package, rules in TOPOLOGY.items():
        assert "orchestrator" not in {
            entry.split(".")[0] for entry in rules.may_import
        }, f"{package} may import the orchestrator"


def test_audit_reads_types_from_everywhere():
    """The inverse direction is allowed and expected — it has to describe everything."""
    seen = {
        name.split(".")[0]
        for path in sorted((SRC / "audit").rglob("*.py"))
        for _, name in imports_in(path)
    }
    assert {"signals", "research", "sizing", "risk_gate"} <= seen


def test_the_allowed_edges_form_a_dag():
    """No cycles. A cycle means two packages that cannot be reasoned about apart."""
    graph = {
        package: {entry.split(".")[0] for entry in rules.may_import}
        for package, rules in TOPOLOGY.items()
    }
    visiting: set[str] = set()
    done: set[str] = set()

    def visit(node: str, path: tuple[str, ...]) -> None:
        if node in done:
            return
        assert node not in visiting, f"import cycle: {' -> '.join(path + (node,))}"
        visiting.add(node)
        for neighbour in sorted(graph.get(node, ())):
            visit(neighbour, path + (node,))
        visiting.discard(node)
        done.add(node)

    for package in sorted(graph):
        visit(package, ())
