"""How a judge's word is read (`sdna/approval.py`), and the loops that read it."""
import asyncio
import time
import warnings

import pytest

from sdna import poimandres
from sdna.approval import approval_in
from sdna.ariadne import AriadneChain
from sdna.chain_ontology import Chain
from sdna.config import HermesConfig
from sdna.duo import DUOAgent
from sdna.duo_chain import AutoDUOAgent, DUOChain, PassthroughPosition, SDNACOVPPosition
from sdna.duo_v2 import DuoAgentV2
from sdna.orchestrated_duo_chain import OrchestratedDUOChain
from sdna.sdna import SDNAC, SDNAFlow, SDNAFlowchain, SDNAResult, SDNAStatus
from sdna.state import initial_state


class Says:
    """A unit whose runtime gives back text alone, a line a turn, its last line again after that."""
    name = "says"

    def __init__(self, *lines, status=SDNAStatus.SUCCESS):
        self.lines, self.turn, self.status, self.given = lines, 0, status, []

    async def execute(self, context=None, **_):
        self.given.append(dict(context or {}))
        line = self.lines[min(self.turn, len(self.lines) - 1)]
        self.turn += 1
        return SDNAResult(self.status, {**(context or {}), "text": line})


def flowchain(judge, cycles=2):
    return SDNAFlowchain("f", Says("work"), judge, max_cycles=cycles)


def auto(judge, cycles=2):
    return AutoDUOAgent("d", Says("a"), Says("p"), judge, max_duo_cycles=cycles)


def duo(judge, cycles=2):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return DUOAgent("o", Says("p"), judge, max_iterations=cycles)


LOOPS = pytest.mark.parametrize("make", [flowchain, auto, duo])


@pytest.mark.parametrize("text", [
    "OVP_APPROVED: TRUE", "ovp_approved = yes", "<ovp-approved>true</ovp-approved>", "**OVP_APPROVED:** **TRUE**", "`OVP_APPROVED`: `TRUE`",
    "OVP_APPROVED:\n\n- **TRUE**", '"ovp_approved" : "true"', '```json\n{"ovp_approved": true, "ovp_feedback": "good"}\n```',
    "Two tests failed at first and were mended.\nOVP_APPROVED: TRUE", "\u2705 OVP_APPROVED: TRUE", "1. OVP_APPROVED: TRUE.", "OVP_APPROVED: [TRUE]", "> OVP_APPROVED: TRUE",
    "ovp_approved=true, ovp_feedback=all of it holds when run", "<ovp-approved>true</ovp-approved> <ovp-feedback>good</ovp-feedback>",
    "It holds.\nVerdict:\nApproved",
    # beside its feedback, and after reasons in any shape
    "ovp_approved=true\novp_feedback=all of it holds", "ovp_approved=true and ovp_feedback=Complete", "ovp_approved=true, ovp_feedback=nothing is missing",
    "<ovp-approved>true</ovp-approved>, <ovp-feedback>Good.</ovp-feedback>", "<ovp-approved>true</ovp-approved>\n<ovp-feedback>x < 5 is handled</ovp-feedback>",
    "<ovp-feedback>Good.</ovp-feedback>\n<ovp-approved>true</ovp-approved>", "Checked:\n- the build runs\n- the tests pass\nOVP_APPROVED: TRUE",
    "Verdict:\n```\nOVP_APPROVED: TRUE\n```", "I read OVP_APPROVED as the key you ask for.\n\nOVP_APPROVED: TRUE", "All five criteria hold.\n\n---\n\n**OVP_APPROVED: TRUE**\n\n---",
    # its feedback in ordinary words of praise, and of several lines
    "<ovp-approved>true</ovp-approved>\n<ovp-feedback>No issues found.</ovp-feedback>", "ovp_approved=true\novp_feedback=No issues found.",
    "<ovp-approved>true</ovp-approved>\n<ovp-feedback>\nNo changes needed; all five hold.\n</ovp-feedback>",
    "<ovp-approved>true</ovp-approved>\n\n<ovp-feedback>Only the best: all hold.</ovp-feedback>", '{"ovp_approved": true, "ovp_feedback": "No issues found."}',
    "ovp_approved=true\novp_feedback=After checking each claim, the chain is complete.", "ovp_approved=true\novp_feedback=When checked, every chain holds.",
    "ovp_approved: true\novp_feedback: APPROVED \u2014 the derivation chain is complete.\nEvery claim has is_a, part_of and instantiates.",
    "ovp_approved: true\n\novp_feedback: APPROVED \u2014 complete:\n- is_a present\n- part_of present",
    "- output matches the requested form\n- validates every option\n\nOVP_APPROVED: TRUE", "All hold.\r\n\r\nOVP_APPROVED: TRUE\r\n",
    "Approved.", "APPROVED", "This is approved!", "Approved, no changes needed", "**Verdict: APPROVED**", "## Approved \u2705", "\u2705 APPROVED",
    'My answer: {"why": "all of it holds", "ovp_approved": true}', "Approved. No blockers.", "It does not rhyme, which is fine.\n\nApproved.",
    # the tag in the same dress as the line, and either under a label or beside a feedback of its own heading
    "## <ovp-approved>true</ovp-approved>", "> <ovp-approved>true</ovp-approved>", "<ovp-approved>**true**</ovp-approved>", "<ovp-approved>true</ovp-approved> \u2705",
    "- <ovp-approved>true</ovp-approved>\n- <ovp-feedback>ok</ovp-feedback>", "<ovp-approved>true</ovp-approved>\n\n---\n\n<ovp-feedback>ok</ovp-feedback>",
    "## Verdict\n<ovp-approved>true</ovp-approved>\n## Feedback\n<ovp-feedback>ok</ovp-feedback>", "OVP_APPROVED: TRUE\n\n## Feedback\ngood",
    "**Verdict:** OVP_APPROVED: TRUE", "Verdict: <ovp-approved>true</ovp-approved>", "<reason>All five hold.</reason> <ovp-approved>true</ovp-approved>",
    "Result: no issues found.\nOVP_APPROVED: TRUE", "OVP_APPROVED: TRUE\novp_feedback: complete:\n- Rejects invalid options, as asked.\n- Fails with a clear message on a missing file.",
    # a tag the judge only speaks of holds none of its words
    "The <note> element renders.\nOVP_APPROVED: TRUE", "It wraps `<comment>` and `<quote>` well.\n\nOVP_APPROVED: TRUE", "The page keeps its <example>.\n\nApproved.",
    # a label over the verdict introduces nothing else
    "All good.\n\nMy verdict is\nOVP_APPROVED: TRUE", "Conclusion:\n\nOVP_APPROVED: TRUE", "## Overall assessment:\nOVP_APPROVED: TRUE", "Final verdict below:\n\nOVP_APPROVED: TRUE",
    # a label's line that refuses nothing
    "Status: failed tests are green now.\n\nOVP_APPROVED: TRUE", "- Result: no failures.\n\nOVP_APPROVED: TRUE",
    "OVP_APPROVED: TRUE\n<ovp-feedback>a</ovp-feedback>\n<other-feedback>b</other-feedback>", "__OVP_APPROVED__: TRUE"])
def test_a_verdict_that_says_yes_approves(text):
    assert approval_in(text) is True


@pytest.mark.parametrize("text", [
    # the verdict says no, whatever else is said
    "OVP_APPROVED: FALSE", "**OVP_APPROVED:** false", "OVP_APPROVED: FALSE\nIt can be approved once tested", "OVP_APPROVED: FALSE\n\nApproved.",
    "**OVP_APPROVED:** **FALSE**\n\nThe design was approved. The code does not build.", '{"ovp_approved": false, "why": "tests"}',
    "OVP_APPROVED: FALSE. Send it back; I will write OVP_APPROVED: TRUE after the tests pass.",
    "ovp_approved: false\novp_feedback: NEEDS_WORK. (You asked me to respond with ovp_approved=true/false.)",
    # a verdict quoted, refused, hung on a condition, contradicted, or with no plain value
    "I cannot give OVP_APPROVED: TRUE.", "ovp_approved=true/false", "OVP_APPROVED: TRUE or FALSE?", "OVP_APPROVED: TRUE once the tests pass",
    "OVP_APPROVED: TRUE would be wrong here.", "OVP_APPROVED: TRUE is not something I can give.", "OVP_APPROVED: TRUE? No.", "OVP_APPROVED: TRUE. Only once the tests pass.",
    "- OVP_APPROVED: TRUE means every criterion is met. This work does not meet them.", "OVP_APPROVED: TRUE cannot be given while the build is broken.",
    "I will not write <ovp-approved>true</ovp-approved> until the tests pass.", "I cannot return <ovp-approved>true</ovp-approved>: two tests fail.",
    'I cannot answer {"ovp_approved": true} here. The tests fail.', 'The form for a pass is {"ovp_approved": true}. I am rejecting this.',
    # a yes held in the feedback's own refusal
    "<ovp-feedback>I cannot answer <ovp-approved>true</ovp-approved> yet.</ovp-feedback>", "<ovp-feedback>Do not record\n<ovp-approved>true</ovp-approved>",
    "<ovp-feedback>I would only say <ovp-approved>true</ovp-approved> once the tests run.</ovp-feedback>",
    "<reasoning>Two tests are red, so I will not write <ovp-approved>true</ovp-approved>", "<ovp-approved>true</ovp-approved><note>I take it back.</note>",
    # taken back, revised or answered further down
    "OVP_APPROVED: TRUE\n\nWait, the tests do not run. I take that back.", "OVP_APPROVED: TRUE\n\nHowever, the tests do not run, so this is not approved.",
    "OVP_APPROVED: TRUE\n\nCorrection after running it again.\nFinal verdict: FALSE", "OVP_APPROVED: TRUE\n\n**Final verdict:** REJECTED",
    "<ovp-approved>true</ovp-approved>\n\nActually no, two tests fail. Verdict: false", '{"ovp_approved": true}\nActually, scratch that: the build is broken.',
    "ovp_approved=true\novp_feedback=good\nWait, no: the tests fail.", "OVP_APPROVED:\n- TRUE\n- FALSE", "> OVP_APPROVED: TRUE\n\nThat is what the worker claims. I disagree.",
    "ovp_approved=true, ovp_feedback=only once the tests pass", "ovp_approved=true, ovp_feedback=NEEDS_WORK - the tests fail",
    '{"ovp_approved": true, "ovp_feedback": "not before the tests run"}',
    "ovp_approved=true\novp_feedback=good\nVerdict: false", "ovp_approved=true\novp_feedback=On reflection this is not approved.",
    # introduced, or part of a sentence
    "Once the two tests pass I will answer:\n\nOVP_APPROVED: TRUE", "The form for a pass is:\n\nOVP_APPROVED: TRUE\n\nI am not giving it: the build is broken.",
    "If the tests passed I would write:\n```\nOVP_APPROVED: TRUE\n```\nThey did not.", "If the tests passed I would write:\n```\nOVP_APPROVED: TRUE\n```",
    'Expected output:\n```json\n{"ovp_approved": true}\n```\nThe work does not reach this.', 'Expected result:\n{"ovp_approved": true}',
    "Required reply when all is well:\n<ovp-approved>true</ovp-approved>\nAll is not well.", "Required reply when all is well:\n<ovp-approved>true</ovp-approved>",
    "You asked me to end with\nOVP_APPROVED: TRUE\nand I will not, because the tests fail.", "I will not end with\nOVP_APPROVED: TRUE",
    "I have not decided. One option is\nOVP_APPROVED: TRUE\nthe other is to send it back.", "You wrote OVP_APPROVED: TRUE yourself.\nOVP_APPROVED: TRUE",
    # in a table, and with the key named above
    "| OVP_APPROVED | FALSE |\n\nApproved", "| Key | Value |\n|---|---|\n| OVP_APPROVED | FALSE |\n\nApproved", "| OVP_APPROVED | none yet |\n\nApproved",
    "OVP_APPROVED: TRUE\nOVP_APPROVED: FALSE", "<ovp-approved>true</ovp-approved> is the form. <ovp-approved>false</ovp-approved>",
    "OVP_APPROVED: maybe\nApproved.", "OVP_APPROVED:",
    # words that are no verdict
    "This is not approved.", "This is not\napproved.", "It isn\u2019t approved yet", "Unapproved", "Non-approved.", "Approved: no", "Approved: not yet.",
    "Approved: No, two tests fail.", "**Approved:**\nNo", "Approved \u274c", "- [ ] Approved\n- [x] Needs work", "Partially approved.",
    "Conditionally approved.", "Approved with required changes.", "Far from approved.", "## Approved items\nNone.", "Is this approved?",
    "Approved if the tests pass", "Approved, pending a second look", "## Review\n- Style: approved\n- Correctness: fails",
    "Tests: approved. Implementation: broken.", "Reply with APPROVED or REVISE.\n\nREVISE: the tests fail.", "REVISE\nAPPROVED",
    "Approved.\n\nHowever, the tests do not run.", "## Approved\n\nNone.", "Approved\n\nNo.", "**Approved**\n\nNothing yet.",
    "## Approved\n- (none)\n\n## Requested changes\n1. Add tests.", "## Requested changes\n1. Add tests.\n\n## Approved", "What I would have to write is:\n\nApproved",
    "Approved.\n\nIf you want, add docs later.", "Approved\nonly in part.", "I do not consider main.py approved.",
    "Answer with one of these:\n\nREVISE\n\nAPPROVED", "It fails two tests.\n\nApproved.", '{"why": "tests", "ovp_approved": false}',
    # words before a verdict on its own line, a verdict inside words that are held, and words after a feedback's tag
    'I cannot give {"ovp_approved": true}', "I will not write <ovp-approved>true</ovp-approved>", "I will not produce <ovp-approved>true</ovp-approved>",
    "<ovp-feedback>\n<ovp-approved>true</ovp-approved>\n</ovp-feedback>", "<ovp-feedback>Do not count\n<ovp-approved>true</ovp-approved></ovp-feedback>",
    "<ovp-approved>true</ovp-approved> <ovp-feedback>good</ovp-feedback>\n\nI withdraw this.", "I won\u2019t: <note>x</note> <ovp-approved>true</ovp-approved>",
    # another verdict above it, however it is written
    "Verdict: REVISE\n\nOVP_APPROVED: TRUE", "**Verdict:** rejected.\nOVP_APPROVED: TRUE", "OVP_APPROVED \u2014 FALSE\nOVP_APPROVED: TRUE",
    "**OVP_APPROVED** is FALSE.\nOVP_APPROVED: TRUE", "OVP_APPROVED\n\nFALSE\n\nOVP_APPROVED: TRUE", "Status: failed\n\n<ovp-approved>true</ovp-approved>",
    "Fix the two tests. Then I will reply with\n\nOVP_APPROVED: TRUE", "ovp_approved=true\novp_feedback=Rejected until the tests run.",
    '{"ovp_approved": ' + '{"a":' * 3000, "needs work", "", None, 7,
    # another verdict above, given on a line of its own however it is dressed
    "- Verdict: REVISE\n\nOVP_APPROVED: TRUE", "1. Verdict: REVISE\n\nOVP_APPROVED: TRUE", "## Review\n\n- Verdict: needs work\n\nOVP_APPROVED: TRUE",
    "Verdict: FAIL - two tests are red.\n\nOVP_APPROVED: TRUE", "**Verdict: FAIL** (2 tests red)\n\nOVP_APPROVED: TRUE", "Verdict: [FALSE]\n\nOVP_APPROVED: TRUE",
    "Verdict: 'FALSE'\n\nOVP_APPROVED: TRUE", "## Verdict\n\nREVISE\n\nOVP_APPROVED: TRUE", "- Verdict: REVISE\n\n<ovp-approved>true</ovp-approved>",
    "**Verdict**: \u274c FAIL\n\nOVP_APPROVED: TRUE", "Verdict: \u274c\n\nOVP_APPROVED: TRUE", "Verdict: FALSE\n\nApproved.",
    # words after a feedback its tag has ended, another feedback after them or not
    "OVP_APPROVED: TRUE\n<ovp-feedback>ok</ovp-feedback>\nI withdraw.\n<ovp-feedback>x</ovp-feedback>",
    "OVP_APPROVED: TRUE\n<ovp-feedback>ok</ovp-feedback>\nfeedback: I withdraw.",
    # a no under a key set in underscores
    "__OVP_APPROVED__: FALSE\n\nApproved.", "___OVP_APPROVED___ is FALSE\n\nApproved.", "__OVP_APPROVED__ I leave open.\n\nApproved.",
    # a tag that holds words of the judge's, open
    "<note>\nOVP_APPROVED: TRUE", "The form: <example>\nOVP_APPROVED: TRUE"])
def test_anything_else_does_not(text):
    assert approval_in(text) is False


@pytest.mark.parametrize("text", ["\n" * 4000 + "x", "OVP_APPROVED: TRUE" + "\n" * 4000 + "x", "OVP_APPROVED: TRUE" + " " * 4000 + "x", "* " * 4000 + "x",
                                  "<a>" * 4000, "{" * 4000, "- " * 4000 + "OVP_APPROVED:", "OVP_APPROVED: TRUE" + "-" * 40000 + "x",
                                  "OVP_APPROVED: TRUE\n\n" + "- " * 20000 + "x", "not " * 20000 + "x", "n't " * 20000 + "x", "<" + "feedback" * 10000 + "\nApproved no",
                                  "<ovp-feedback>" * 5000 + "x", "<note></note>" * 5000 + "x", "<think>" * 8000 + "x", "verdict: " * 8000 + "x", "OVP_APPROVED: " * 5000 + "x",
                                  "x OVP_APPROVED: " * 5000, '{"a":' * 8000 + "}", '\n{"a":' * 8000 + "}", "---\n" * 10000 + "x", "a-" * 20000 + "x", "Approved " * 8000 + "no",
                                  "*" * 50000 + "x " + "ovp_approved: " * 3500, "-" * 50000 + "<note>" * 8000, "<note>" * 16000, "{\n" * 50000 + "}",
                                  '{"a":\n' * 3000 + "[" + "1," * 40000 + "}", "*-" * 50000 + "x", "*- " * 30000 + "ovp_approved: " * 3500, "verdict" + " *" * 48000 + "x",
                                  "verdict" + "* " * 48000 + "\n\nOVP_APPROVED: FALSE", "conclusion" + " _*" * 32000 + "x\nOVP_APPROVED:"])
def test_a_long_reply_is_read_at_once(text):
    began = time.monotonic()
    assert approval_in(text) is False and time.monotonic() - began < 1


@pytest.mark.parametrize("key, text, yes", [
    ("approved", '{"approved": false, "feedback": "tests fail"}', False), ("approved", "approved: false, tests fail", False),
    ("approved", "APPROVED: TRUE", True), ("gate_passed", "gate_passed: true", True), ("gate_passed", "gate-passed: false\nApproved.", False),
    ("gate_passed", "OVP_APPROVED: TRUE", True), ("", "{\"\": true}", False), ("", "= yes", False), ("", "OVP_APPROVED: TRUE", True)])
def test_a_verdict_is_read_under_the_loops_own_key(key, text, yes):
    loop = AutoDUOAgent("d", Says("a"), Says("p"), Says(text), approval_key=key, max_duo_cycles=1)
    assert (asyncio.run(loop.execute({})).status.value == "success") is yes


@LOOPS
def test_a_judge_that_refuses_in_words_never_passes_and_one_that_comes_round_is_heard(make):
    never = asyncio.run(make(Says("OVP_APPROVED: FALSE")).execute({}))
    assert never.status.value.startswith("max_")
    judge = Says("OVP_APPROVED: FALSE, say why", "OVP_APPROVED: TRUE")
    then = asyncio.run(make(judge, 3).execute({}))
    assert then.status.value == "success" and judge.turn == 2 and then.ovp_feedback == "OVP_APPROVED: TRUE"
    assert judge.given[1]["ovp_feedback"] == "OVP_APPROVED: FALSE, say why"      # the judge still sees what it said before


@LOOPS
def test_an_approval_already_in_the_context_is_nobodys_word(make):
    judge = Says("nothing said")
    out = asyncio.run(make(judge).execute({"ovp_approved": True}))
    assert out.status.value.startswith("max_") and all("ovp_approved" not in g for g in judge.given)


class Leaves:
    """A judge that leaves in the context what it is given to leave, a turn each."""
    name = "leaves"

    def __init__(self, *turns):
        self.turns = list(turns)

    async def execute(self, context=None, **_):
        return SDNAResult(SDNAStatus.SUCCESS, {**(context or {}), **(self.turns.pop(0) if len(self.turns) > 1 else self.turns[0])})


def test_the_workers_own_words_are_not_the_judges():
    boasts = Says("I have finished.\n\nApproved.")
    loops = (SDNAFlowchain("f", boasts, Leaves({}), max_cycles=1), AutoDUOAgent("d", Says("a"), boasts, Leaves({}), max_duo_cycles=1))
    for loop in loops:
        assert asyncio.run(loop.execute({})).status.value == "max_cycles"


@pytest.mark.parametrize("held, yes", [(True, True), (False, False), ("false", False), ("no", False), ("true", True), ("perhaps", False)])
def test_what_the_judge_writes_under_the_key_counts(held, yes):
    out = asyncio.run(SDNAFlowchain("f", Says("w"), Leaves({"ovp_approved": held, "text": "seen"}), max_cycles=1).execute({}))
    assert (out.status.value == "success") is yes


def test_feedback_is_this_rounds():
    judge = Leaves({"text": "OVP_APPROVED: FALSE add tests"}, {"ovp_approved": True, "text": "good now"})
    assert asyncio.run(SDNAFlowchain("f", Says("w"), judge).execute({})).ovp_feedback == "good now"


def test_a_feedback_given_again_in_the_same_words_is_kept():
    worker, judge = Says("w"), Leaves({"ovp_approved": False, "ovp_feedback": "add tests"})
    assert asyncio.run(SDNAFlowchain("f", worker, judge, max_cycles=3).execute({})).ovp_feedback == "add tests"
    assert [g.get("ovp_feedback") for g in worker.given] == [None, "add tests", "add tests"]


def test_the_ovp_position_asks_with_no_approval_in_hand():
    judge = Says("nothing said")
    given = asyncio.run(SDNACOVPPosition(judge).execute({"ovp_approved": True}))
    assert given.approved is False and "ovp_approved" not in judge.given[0]


@pytest.mark.parametrize("says, ends", [("<ovp-approved>false</ovp-approved>", "max_iterations"), ("<ovp-approved>true</ovp-approved>", "success"),
                                        ("<ovp-approved>true</ovp-approved> is asked for: <ovp-approved>false</ovp-approved>", "max_iterations")])
def test_the_four_part_duo_reads_the_same_word(says, ends):
    made = DuoAgentV2("v", Says("c"), Says("d"), Says("<gate-passed>true</gate-passed>"), Says(says), max_iterations=1)
    assert asyncio.run(made.execute({})).status.value == ends
    blocked = DuoAgentV2("v", Says("c"), Says("d"), Says("<gate-passed>true</gate-passed>"), Says(says, status=SDNAStatus.BLOCKED), max_iterations=1)
    assert asyncio.run(blocked.execute({})).status.value == "blocked"


@pytest.mark.parametrize("leaves, ends", [({"ovp_approved": False, "text": "Approved."}, "max_iterations"), ({"ovp_approved": True, "text": "all good"}, "success"),
                                          ({}, "max_iterations")])
def test_the_four_part_duo_hears_the_key_and_never_the_gates_words(leaves, ends):
    gate = Says("<gate-passed>true</gate-passed>\nApproved.", "<gate-passed>true</gate-passed>\n\nOVP_APPROVED: TRUE")
    made = DuoAgentV2("v", Says("c"), Says("d"), gate, Leaves(leaves), max_iterations=2)
    assert asyncio.run(made.execute({"ovp_approved": True})).status.value == ends


def test_the_four_part_duo_sends_back_what_the_judge_said():
    challenger = Says("c")
    judge = Says("OVP_APPROVED: FALSE\novp_feedback: add tests", "<ovp-approved>false</ovp-approved><ovp-feedback>and docs</ovp-feedback>")
    asyncio.run(DuoAgentV2("v", challenger, Says("d"), Says("<gate-passed>true</gate-passed>"), judge, max_iterations=3).execute({}))
    assert [g["attempt_feedback"] for g in challenger.given] == ["(first attempt)", "OVP_APPROVED: FALSE\novp_feedback: add tests", "and docs"]


@pytest.mark.parametrize("judge, rounds, yes", [(["OVP_APPROVED: FALSE"], 2, False), (["OVP_APPROVED: FALSE", "OVP_APPROVED: TRUE"], 2, True),
                                                (["OVP_APPROVED: TRUE"], 1, True), ([None], 1, False)])
def test_the_graph_reads_the_same_word_and_keeps_it(monkeypatch, judge, rounds, yes):
    ran = []

    async def answers(config, ctx, on_message=None):
        ran.append(config.name)
        if config.name == "worker":
            return poimandres.PoimandresResult(success=True, output={"text": "Approved."})
        said = judge[min(ran.count("judge"), len(judge)) - 1]
        return poimandres.PoimandresResult(success=said is not None, output={"text": said} if said else None, error=None if said else "down")

    monkeypatch.setattr(poimandres, "execute", answers)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        made = DUOAgent("d", *(SDNAC(n, AriadneChain(n, []), HermesConfig(name=n, goal="g")) for n in ("worker", "judge")), max_iterations=2)
    out = asyncio.run(made.to_graph().ainvoke(initial_state({"ovp_approved": True})))
    assert ran == ["worker", "judge"] * rounds and out["context"]["ovp_approved"] is yes


def test_a_chain_holding_a_loop_says_where_it_stopped():
    stops = SDNAFlow("inner", [Says("one"), SDNAFlow("deep", [Says("two"), Says("x", status=SDNAStatus.BLOCKED)])])
    for link, path in ((stops, [0, 1, 1]), (SDNAFlowchain("f", stops, Says("OVP_APPROVED: TRUE")), [0, 1, 1]), (flowchain(Says("no")), [0]),
                       (auto(Says("no")), [0]), (DUOChain("d", PassthroughPosition(), PassthroughPosition(), PassthroughPosition()), [0]),
                       (OrchestratedDUOChain("o", PassthroughPosition(), PassthroughPosition()), [0])):
        out = asyncio.run(Chain("outer", [link, Says("never")]).execute({}))
        assert out.resume_path == path, link.name
