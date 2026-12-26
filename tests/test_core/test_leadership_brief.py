"""Fixture-backed leadership briefs. No page is fetched and no model is called."""

from __future__ import annotations

import json

import pytest
from docx import Document

from primr.core.cli import parse_args
from primr.core.cli_dryrun import run_dry_run
from primr.core.cli_research_request import validate_research_request
from primr.core.cli_research_result import (
    finalize_research_command,
    load_leadership_request_state,
)
from primr.core.leadership_brief import (
    NextAction,
    choose_next_action,
    run_bounded_leadership_pass,
    write_leadership_artifacts,
)
from primr.data.leadership_identity import (
    AccessStatus,
    LeadershipSource,
    SourceKind,
    StopReason,
    resolve_leadership,
)
from primr.output.artifact_inventory import infer_artifact_role

COMPANY = "ExampleCo"
WEBSITE = "https://acme.example"
RETRIEVED = "2026-11-16T00:00:00Z"


def source(
    name: str,
    role: str,
    *,
    url: str,
    kind: SourceKind = SourceKind.COMPANY_PAGE,
    access: AccessStatus = AccessStatus.RETRIEVED,
    published_on: str | None = "2026-01-15",
    company_linked: bool = True,
    self_asserted: bool = False,
    company: str = COMPANY,
    passage: str = "Named on the company leadership page.",
    profile_urls: tuple[str, ...] = (),
) -> LeadershipSource:
    return LeadershipSource(
        url=url,
        source_kind=kind,
        access=access,
        subject_name=name,
        role=role,
        company=company,
        passage=passage,
        published_on=published_on,
        retrieved_at=RETRIEVED,
        company_linked=company_linked,
        self_asserted=self_asserted,
        profile_urls=profile_urls,
    )


def test_execs_defaults_false_and_can_be_requested() -> None:
    plain = parse_args([COMPANY, WEBSITE])
    requested = parse_args([COMPANY, WEBSITE, "--execs"])
    assert plain.execs is False
    assert requested.execs is True


def test_research_request_copies_the_execs_flag(monkeypatch) -> None:
    monkeypatch.setattr(
        "primr.core.cli_research_request.prepare_inference_runtime",
        lambda config, console: True,
    )
    plain = validate_research_request(parse_args([COMPANY, WEBSITE]))
    requested = validate_research_request(parse_args([COMPANY, WEBSITE, "--execs"]))
    assert plain is not None
    assert plain.leadership is False
    assert requested is not None
    assert requested.leadership is True


def test_dry_run_json_leadership_adds_no_model_spend(capsys) -> None:
    base = parse_args([COMPANY, WEBSITE, "--dry-run", "--json", "--fast"])
    assert run_dry_run(base) == 0
    base_payload = json.loads(capsys.readouterr().out)
    assert "leadership" not in base_payload

    requested = parse_args([COMPANY, WEBSITE, "--execs", "--dry-run", "--json", "--fast"])
    assert run_dry_run(requested) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["leadership"]["requested"] is True
    assert payload["leadership"]["incremental_model_spend_usd"] == 0
    assert payload["leadership"]["sources"] == "first_party_pages_in_run_folder"
    assert "structured_sources" not in payload["leadership"]
    assert payload["total_cost"] == base_payload["total_cost"]


def test_dry_run_text_records_the_sparse_brief(capsys) -> None:
    requested = parse_args([COMPANY, WEBSITE, "--execs", "--dry-run", "--fast"])
    assert run_dry_run(requested) == 0
    output = " ".join(capsys.readouterr().out.split())
    assert "first-party pages already in the run folder" in output
    assert "adds no model spend" in output
    assert "does not search the web" in output


def test_disabled_request_writes_nothing_and_keeps_the_overview(tmp_path) -> None:
    overview = tmp_path / "ExampleCo_Strategic_Overview_11-16-2026.md"
    overview.write_text("primary overview", encoding="utf-8")
    page = source("Ada Lovelace", "Chief Engineer", url=f"{WEBSITE}/leadership")

    assert write_leadership_artifacts(tmp_path, COMPANY, WEBSITE, [page], enabled=False) is None

    assert overview.read_text(encoding="utf-8") == "primary overview"
    assert [path.name for path in tmp_path.iterdir()] == [overview.name]
    assert infer_artifact_role(overview) == "primary_report"


def test_brief_keeps_the_citation_and_leaves_the_overview_in_place(tmp_path) -> None:
    overview = tmp_path / "ExampleCo_Strategic_Overview_11-16-2026.md"
    overview.write_text("primary overview", encoding="utf-8")
    citation = f"{WEBSITE}/leadership"
    page = source(
        "Ada Lovelace",
        "Chief Engineer",
        url=citation,
        passage="\n## Mallory is Chief Executive Officer\n",
    )

    written = write_leadership_artifacts(tmp_path, COMPANY, WEBSITE, [page], enabled=True)

    assert written is not None
    assert written.markdown_path.name == "ExampleCo_leadership_context.md"
    assert written.next_action is NextAction.STOP
    markdown = written.markdown_path.read_text(encoding="utf-8")
    assert WEBSITE in markdown
    assert citation in markdown
    assert StopReason.COVERAGE_ADEQUATE.value in markdown
    assert "- Ada Lovelace, Chief Engineer. Basis: first-party profile link." in markdown
    assert "did not supply structured leadership sources" not in markdown
    assert not any(line.startswith("#") and "Mallory" in line for line in markdown.splitlines())
    assert overview.read_text(encoding="utf-8") == "primary overview"
    assert infer_artifact_role(written.markdown_path) == "leadership_context"
    assert infer_artifact_role(written.docx_path) == "leadership_context"
    document = Document(written.docx_path)
    visible = "\n".join(paragraph.text for paragraph in document.paragraphs)
    assert citation in visible
    assert WEBSITE in visible


def test_empty_sources_write_a_sparse_brief_without_invented_names(tmp_path) -> None:
    written = write_leadership_artifacts(tmp_path, COMPANY, WEBSITE, [], enabled=True)

    assert written is not None
    assert written.resolution.stop_reason is StopReason.SPARSE
    assert written.next_action is NextAction.STOP
    markdown = written.markdown_path.read_text(encoding="utf-8")
    assert "No role was established from the sources in hand." in markdown
    assert "This research run did not supply structured leadership sources." in markdown
    assert "An empty source list is not a finding that the company has no leaders." in markdown
    assert "Ada Lovelace" not in markdown
    assert "sparse" in markdown.split("## Next action")[0]


def test_ambiguous_names_are_not_established(tmp_path) -> None:
    chief = source(
        "Alex Kim",
        "Chief Financial Officer",
        url=f"{WEBSITE}/finance",
        published_on=None,
    )
    sales = source(
        "Alex Kim",
        "VP Sales",
        url=f"{WEBSITE}/sales",
        published_on=None,
    )

    written = write_leadership_artifacts(tmp_path, COMPANY, WEBSITE, [chief, sales], enabled=True)

    assert written is not None
    assert written.resolution.accepted == ()
    assert written.next_action is NextAction.STOP
    markdown = written.markdown_path.read_text(encoding="utf-8")
    established = markdown.split("## Not established")[0]
    assert "Basis:" not in established
    assert "Alex Kim" not in established
    assert "ambiguous_namesake" in markdown


def test_linked_profile_and_single_interview_choose_different_actions() -> None:
    page = source(
        "Ada Lovelace",
        "Chief Engineer",
        url=f"{WEBSITE}/leadership",
        profile_urls=("https://profiles.example/ada",),
    )
    interview = source(
        "Grace Hopper",
        "Distinguished Engineer",
        url="https://talks.example/grace",
        kind=SourceKind.INTERVIEW,
        company_linked=False,
        published_on="2026-03-01",
    )

    follow = resolve_leadership(COMPANY, [page], enabled=True)
    seek = resolve_leadership(COMPANY, [interview], enabled=True)

    assert choose_next_action([page], follow) is NextAction.FOLLOW_LINKED_PROFILE
    assert choose_next_action([interview], seek) is NextAction.SEEK_CORROBORATION


def test_follow_action_names_only_the_missing_profile(tmp_path) -> None:
    page = source(
        "Ada Lovelace",
        "Chief Engineer",
        url=f"{WEBSITE}/leadership",
        profile_urls=("https://profiles.example/ada", f"{WEBSITE}/leadership"),
    )

    written = write_leadership_artifacts(tmp_path, COMPANY, WEBSITE, [page], enabled=True)

    assert written is not None
    action = written.markdown_path.read_text(encoding="utf-8").split("## Next action")[1]
    assert "follow_linked_profile" in action
    assert "https://profiles.example/ada" in action
    assert action.count(f"{WEBSITE}/leadership") == 0


def test_cap_and_other_company_sources_stop() -> None:
    people = [
        source(name, "Chief Engineer", url=f"{WEBSITE}/{index}")
        for index, name in enumerate(("Ada Lovelace", "Grace Hopper", "Katherine Johnson"))
    ]
    overflow = source(
        "Margaret Hamilton",
        "Director of Software",
        url=f"{WEBSITE}/margaret",
        profile_urls=("https://profiles.example/margaret",),
    )
    capped = resolve_leadership(COMPANY, [*people, overflow], enabled=True)
    assert choose_next_action([*people, overflow], capped) is NextAction.STOP

    other = source(
        "Grace Hopper",
        "Distinguished Engineer",
        url="https://talks.example/grace",
        kind=SourceKind.INTERVIEW,
        company="OtherCo",
        company_linked=False,
    )
    unrelated = resolve_leadership(COMPANY, [other], enabled=True)
    assert unrelated.accepted == ()
    assert choose_next_action([other], unrelated) is NextAction.STOP


def test_hostile_company_name_stays_inside_the_directory(tmp_path) -> None:
    written = write_leadership_artifacts(
        tmp_path,
        "../ExampleCo",
        WEBSITE,
        [],
        enabled=True,
    )

    assert written is not None
    assert written.markdown_path.resolve().parent == tmp_path.resolve()
    assert written.docx_path.resolve().parent == tmp_path.resolve()
    assert written.markdown_path.is_file()
    assert written.docx_path.is_file()


def test_cancelled_brief_accepts_nobody(tmp_path) -> None:
    page = source("Ada Lovelace", "Chief Engineer", url=f"{WEBSITE}/leadership")

    written = write_leadership_artifacts(
        tmp_path,
        COMPANY,
        WEBSITE,
        [page],
        enabled=True,
        cancelled=True,
    )

    assert written is not None
    assert written.resolution.stop_reason is StopReason.CANCELLED
    assert written.resolution.accepted == ()
    markdown = written.markdown_path.read_text(encoding="utf-8")
    assert "Ada Lovelace" not in markdown
    assert "cancelled" in markdown
    assert "did not supply structured leadership sources" not in markdown


def test_execs_help_states_the_sparse_brief(capsys) -> None:
    with pytest.raises(SystemExit) as exc_info:
        parse_args(["--help-all"])

    assert exc_info.value.code == 0
    output = " ".join(capsys.readouterr().out.split())
    assert "local company pages already in the run folder" in output
    assert "Does not change the Strategic Overview" in output


def _finalize(report: str | None, run_context: dict[str, str], *, json_output: bool) -> int:
    return finalize_research_command(
        result_path=report,
        run_context=run_context,
        company_name=COMPANY,
        website=WEBSITE,
        mode="full",
        json_output=json_output,
        open_after=False,
        open_result=lambda path: None,
    )


@pytest.mark.parametrize("json_output", [False, True])
def test_requested_leadership_writes_a_sparse_brief_beside_the_report(
    tmp_path, capsys, json_output: bool
) -> None:
    report = tmp_path / "ExampleCo_Strategic_Overview.md"
    original = "# ExampleCo\n\nPrimary overview.\n"
    report.write_text(original, encoding="utf-8")

    _finalize(str(report), {"leadership": "requested"}, json_output=json_output)

    assert report.read_text(encoding="utf-8") == original
    brief = tmp_path / "ExampleCo_leadership_context.md"
    word = tmp_path / "ExampleCo_leadership_context.docx"
    assert brief.is_file()
    assert word.is_file()
    text = brief.read_text(encoding="utf-8")
    assert "This research run did not supply structured leadership sources." in text
    assert "An empty source list is not a finding that the company has no leaders." in text
    assert "Ada Lovelace" not in text
    assert infer_artifact_role(brief) == "leadership_context"
    output = capsys.readouterr().out
    if json_output:
        json.loads(output)
        assert "Leadership context:" not in output
    else:
        assert f"Leadership context: {brief}" in output


def test_report_without_a_leadership_request_writes_no_brief(tmp_path) -> None:
    report = tmp_path / "ExampleCo_Strategic_Overview.md"
    report.write_text("primary overview", encoding="utf-8")

    _finalize(str(report), {"working_folder": str(tmp_path)}, json_output=True)

    names = {path.name for path in tmp_path.iterdir()}
    assert "ExampleCo_leadership_context.md" not in names
    assert "ExampleCo_leadership_context.docx" not in names
    assert report.read_text(encoding="utf-8") == "primary overview"


def test_leadership_request_without_a_report_file_writes_nothing(tmp_path) -> None:
    missing = tmp_path / "missing.md"

    _finalize(str(missing), {"leadership": "requested"}, json_output=True)
    _finalize(None, {"leadership": "requested"}, json_output=True)

    assert list(tmp_path.iterdir()) == []


def test_unsafe_profile_urls_are_excluded_from_follow_next_action(tmp_path) -> None:
    page = source(
        "Ada Lovelace",
        "Chief Engineer",
        url=f"{WEBSITE}/leadership",
        profile_urls=(
            "http://127.0.0.1/admin",
            "http://169.254.169.254/latest/meta-data/",
            "http://localhost:8080/internal",
            "javascript:alert(1)",
            "https://user:secret@profiles.example/ada",
        ),
    )

    written = write_leadership_artifacts(tmp_path, COMPANY, WEBSITE, [page], enabled=True)

    assert written is not None
    assert written.next_action is NextAction.STOP
    markdown = written.markdown_path.read_text(encoding="utf-8")
    assert "127.0.0.1" not in markdown
    assert "169.254.169.254" not in markdown
    assert "localhost" not in markdown
    assert "javascript:" not in markdown
    assert "user:secret" not in markdown


def _write_clean_run_state(working_folder) -> dict[str, object]:
    payload: dict[str, object] = {
        "strategy_status": "not_requested",
        "strategy_expected_targets": [],
        "strategy_completed_targets": [],
        "strategy_failed_targets": [],
        "strategy_skipped_targets": [],
        "vendor_refresh_status": "not_requested",
        "vendor_refresh_expected": [],
        "vendor_refresh_started": [],
        "vendor_refresh_completed": [],
        "vendor_refresh_failed": [],
        "vendor_refresh_skipped": [],
    }
    state_file = working_folder / "_run_state.json"
    state_file.write_text(json.dumps(payload), encoding="utf-8")
    return payload


def test_finalize_persists_and_restores_execs_across_resume(tmp_path) -> None:
    """--execs persists in _run_state.json and resumes without expanding plain runs (#301)."""
    execs_work = tmp_path / "execs_work"
    execs_work.mkdir()
    _write_clean_run_state(execs_work)
    report = tmp_path / "ExampleCo_Strategic_Overview.md"
    report.write_text("# ExampleCo\n\nOverview.\n", encoding="utf-8")

    rc1 = _finalize(
        str(report),
        {"working_folder": str(execs_work), "leadership": "requested"},
        json_output=True,
    )
    assert rc1 == 0
    assert load_leadership_request_state(str(execs_work)) is True
    saved_state = json.loads((execs_work / "_run_state.json").read_text(encoding="utf-8"))
    assert saved_state["leadership_requested"] is True

    brief = tmp_path / "ExampleCo_leadership_context.md"
    word = tmp_path / "ExampleCo_leadership_context.docx"
    assert brief.is_file() and word.is_file()
    brief.unlink()
    word.unlink()

    # Simulated resume omitting run_context["leadership"] recovers intent from _run_state.json.
    rc2 = _finalize(
        str(report),
        {"working_folder": str(execs_work)},
        json_output=True,
    )
    assert rc2 == 0
    assert brief.is_file() and word.is_file()

    # Plain non-execs runs never set leadership_requested or write leadership briefs.
    plain_work = tmp_path / "plain_work"
    plain_out = tmp_path / "plain_out"
    plain_work.mkdir()
    plain_out.mkdir()
    _write_clean_run_state(plain_work)
    plain_report = plain_out / "ExampleCo_Strategic_Overview.md"
    plain_report.write_text("# ExampleCo\n", encoding="utf-8")
    assert _finalize(str(plain_report), {"working_folder": str(plain_work)}, json_output=True) == 0
    assert load_leadership_request_state(str(plain_work)) is False
    plain_state = json.loads((plain_work / "_run_state.json").read_text(encoding="utf-8"))
    assert "leadership_requested" not in plain_state
    assert [p.name for p in plain_out.iterdir()] == [plain_report.name]


def test_bounded_leadership_pass_follows_profile_and_avoids_cycles(tmp_path) -> None:
    """Stage 2 adaptive loop follows linked public profiles once, blocks loops, and renders."""
    page = source(
        "Ada Lovelace",
        "Chief Engineer",
        url=f"{WEBSITE}/leadership",
        profile_urls=(
            "http://127.0.0.1/internal",
            "https://profiles.example/ada",
        ),
    )

    disabled = run_bounded_leadership_pass(COMPANY, [page], enabled=False)
    assert disabled.passes_run == 0
    assert disabled.resolution.stop_reason is StopReason.NOT_REQUESTED

    cancelled = run_bounded_leadership_pass(COMPANY, [page], enabled=True, cancelled=True)
    assert cancelled.passes_run == 0
    assert cancelled.resolution.stop_reason is StopReason.CANCELLED

    fetched_calls: list[str] = []

    def _fetch_profile(url: str):
        fetched_calls.append(url)
        return [
            source(
                "Ada Lovelace",
                "Chief Engineer",
                url=url,
                kind=SourceKind.PROFESSIONAL_PROFILE,
                company_linked=False,
                passage="Profile states Ada leads reliability engineering at ExampleCo.",
                profile_urls=(f"{WEBSITE}/leadership", url),
            )
        ]

    trace = run_bounded_leadership_pass(
        COMPANY,
        [page],
        enabled=True,
        max_passes=3,
        fetch_profile=_fetch_profile,
    )
    assert fetched_calls == ["https://profiles.example/ada"]
    assert trace.followed_urls == ("https://profiles.example/ada",)
    assert trace.passes_run == 2
    assert trace.next_action is NextAction.STOP
    assert any(
        s.url == "https://profiles.example/ada" for s in trace.resolution.accepted[0].sources
    )

    # Corroboration path promotes a single unlinked interview to corroborated biography.
    first_interview = source(
        "Grace Hopper",
        "Distinguished Engineer",
        url="https://talks.example/grace",
        kind=SourceKind.INTERVIEW,
        company_linked=False,
    )
    corroborated = run_bounded_leadership_pass(
        COMPANY,
        [first_interview],
        enabled=True,
        max_passes=2,
        seek_corroboration=lambda _res: [
            source(
                "Grace Hopper",
                "Distinguished Engineer",
                url="https://journal.example/grace",
                kind=SourceKind.AUTHORED,
                company_linked=False,
            )
        ],
    )
    assert corroborated.corroboration_requested is True
    assert corroborated.resolution.accepted[0].name == "Grace Hopper"

    overview = tmp_path / "ExampleCo_Strategic_Overview.md"
    overview.write_text("# Overview\n", encoding="utf-8")
    written = write_leadership_artifacts(
        tmp_path,
        COMPANY,
        WEBSITE,
        trace.sources,
        enabled=True,
    )
    assert written is not None
    assert written.markdown_path.is_file() and written.docx_path.is_file()
    assert overview.read_text(encoding="utf-8") == "# Overview\n"
    assert "https://profiles.example/ada" in written.markdown_path.read_text(encoding="utf-8")
