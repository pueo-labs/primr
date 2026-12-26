"""Property tests for SKILL.md AgentSkills compliance.

Property 3: SKILL.md AgentSkills Compliance
Validates: FR-2.2, FR-2.3
"""

import json
import re
from pathlib import Path

import pytest
import yaml
from hypothesis import given, settings
from hypothesis import strategies as st

SKILLS_DIR = Path(__file__).parent.parent.parent / "openclaw" / "skills"
SKILL_FILES = list(SKILLS_DIR.glob("*/SKILL.md"))


def parse_skill_file(path: Path) -> tuple[dict, str]:
    """Parse a SKILL.md file into frontmatter and body."""
    content = path.read_text(encoding="utf-8")

    # Split frontmatter from body
    if content.startswith("---"):
        parts = content.split("---", 2)
        if len(parts) >= 3:
            frontmatter = yaml.safe_load(parts[1])
            body = parts[2].strip()
            return frontmatter, body

    raise ValueError(f"Invalid SKILL.md format: {path}")


@pytest.fixture(params=SKILL_FILES, ids=lambda p: p.parent.name)
def skill_file(request) -> Path:
    """Parametrized fixture for all SKILL.md files."""
    return request.param


class TestSkillFrontmatterCompliance:
    """Test SKILL.md YAML frontmatter compliance."""

    def test_yaml_parses_without_errors(self, skill_file: Path) -> None:
        """FR-2.2: YAML frontmatter parses without errors."""
        frontmatter, _ = parse_skill_file(skill_file)
        assert isinstance(frontmatter, dict)

    def test_has_required_name_field(self, skill_file: Path) -> None:
        """FR-2.2: name field is present."""
        frontmatter, _ = parse_skill_file(skill_file)
        assert "name" in frontmatter
        assert isinstance(frontmatter["name"], str)
        assert len(frontmatter["name"]) > 0

    def test_has_required_version_field(self, skill_file: Path) -> None:
        """FR-2.2: version field is present."""
        frontmatter, _ = parse_skill_file(skill_file)
        assert "version" in frontmatter
        # Version should be semver-like
        version = frontmatter["version"]
        assert re.match(r"^\d+\.\d+\.\d+", str(version))

    def test_has_metadata_openclaw_requires_bins(self, skill_file: Path) -> None:
        """FR-2.2: metadata.openclaw.requires.bins contains primr-mcp."""
        frontmatter, _ = parse_skill_file(skill_file)

        assert "metadata" in frontmatter
        assert "openclaw" in frontmatter["metadata"]
        assert "requires" in frontmatter["metadata"]["openclaw"]
        assert "bins" in frontmatter["metadata"]["openclaw"]["requires"]

        bins = frontmatter["metadata"]["openclaw"]["requires"]["bins"]
        assert "primr-mcp" in bins

    def test_has_metadata_openclaw_requires_env(self, skill_file: Path) -> None:
        """FR-2.2: metadata.openclaw.requires.env lists required env vars."""
        frontmatter, _ = parse_skill_file(skill_file)

        if skill_file.parent.name == "primr-research":
            assert "env" not in frontmatter["metadata"]["openclaw"]["requires"]
            return
        env_vars = frontmatter["metadata"]["openclaw"]["requires"]["env"]
        assert isinstance(env_vars, list)
        assert len(env_vars) > 0

        assert "GEMINI_API_KEY" in env_vars
        assert "XAI_API_KEY" in env_vars

    def test_has_tools_array(self, skill_file: Path) -> None:
        """FR-2.2: tools array is present."""
        frontmatter, _ = parse_skill_file(skill_file)
        assert "tools" in frontmatter
        assert isinstance(frontmatter["tools"], list)
        assert len(frontmatter["tools"]) > 0


class TestSkillBodyCompliance:
    """Test SKILL.md markdown body compliance."""

    def test_has_conceptual_framework_section(self, skill_file: Path) -> None:
        """FR-2.3: Markdown body contains 'Conceptual Framework' section."""
        _, body = parse_skill_file(skill_file)
        assert "Conceptual Framework" in body or "conceptual framework" in body.lower()

    def test_has_operational_capabilities_section(self, skill_file: Path) -> None:
        """FR-2.3: Markdown body contains 'Operational Capabilities' section."""
        _, body = parse_skill_file(skill_file)
        assert "Operational Capabilities" in body or "operational capabilities" in body.lower()


class TestPrimrResearchSkillSpecific:
    """Tests specific to primr-research skill."""

    @pytest.fixture
    def research_skill(self) -> tuple[dict, str]:
        """Load primr-research SKILL.md."""
        path = SKILLS_DIR / "primr-research" / "SKILL.md"
        return parse_skill_file(path)

    def test_documents_async_job_model(self, research_skill: tuple[dict, str]) -> None:
        """FR-2.4: Documents async job model."""
        _, body = research_skill
        assert "async" in body.lower() or "job" in body.lower()

    def test_documents_status_monitoring(self, research_skill: tuple[dict, str]) -> None:
        """FR-2.4: Documents status monitoring via primr://research/status."""
        _, body = research_skill
        assert "primr://research/status" in body or "status" in body.lower()

    def test_documents_research_modes(self, research_skill: tuple[dict, str]) -> None:
        """FR-2.4: Documents the current research modes."""
        _, body = research_skill
        assert "scrape" in body.lower()
        assert "deep" in body.lower()
        assert "full" in body.lower()
        assert "premium" in body.lower()

    def test_has_error_handling_section(self, research_skill: tuple[dict, str]) -> None:
        """FR-2.3: Has Error Handling section."""
        _, body = research_skill
        assert "Error Handling" in body or "error handling" in body.lower()


# Property-based test for schema validation
class TestPropertyBasedCompliance:
    """Property-based tests for SKILL.md compliance."""

    @settings(max_examples=100)
    @given(st.sampled_from(SKILL_FILES) if SKILL_FILES else st.nothing())
    def test_all_skills_have_valid_structure(self, skill_path: Path) -> None:
        """Property 3: All SKILL.md files have valid structure."""
        frontmatter, body = parse_skill_file(skill_path)

        # Required frontmatter fields
        assert "name" in frontmatter
        assert "version" in frontmatter
        assert "metadata" in frontmatter
        assert "openclaw" in frontmatter["metadata"]
        assert "requires" in frontmatter["metadata"]["openclaw"]
        assert "bins" in frontmatter["metadata"]["openclaw"]["requires"]
        assert "primr-mcp" in frontmatter["metadata"]["openclaw"]["requires"]["bins"]

        # Required body sections
        body_lower = body.lower()
        assert "conceptual framework" in body_lower or "## conceptual" in body_lower
        assert "operational capabilities" in body_lower or "## operational" in body_lower


@pytest.mark.parametrize(
    "path", sorted((SKILLS_DIR.parents[1] / "claude-code/skills").glob("*/SKILL.md"))
)
def test_claude_metadata(path):
    metadata, body = parse_skill_file(path)
    assert metadata["name"] == path.parent.name
    assert metadata["description"]
    assert body
    if path.parent.name == "company-brief":
        assert metadata["argument-hint"] == '"Company Name" https://company.url'


def _all_shipped_skill_files() -> list[Path]:
    repo_root = SKILLS_DIR.parents[1]
    roots = (
        "skills",
        "claude-code/skills",
        "openclaw/skills",
        "agent-plugin/skills",
        ".agents/skills",
        ".claude/skills",
    )
    paths: list[Path] = []
    for root in roots:
        root_dir = repo_root / root
        if root_dir.is_dir():
            paths.extend(sorted(root_dir.glob("*/SKILL.md")))
    return paths


@pytest.mark.parametrize("path", _all_shipped_skill_files(), ids=lambda p: p.as_posix())
def test_all_shipped_skill_files_have_valid_yaml_and_metadata(path: Path) -> None:
    """All shipped SKILL.md files parse cleanly and declare valid name and description."""
    metadata, body = parse_skill_file(path)
    assert isinstance(metadata, dict)
    assert metadata.get("name") == path.parent.name
    description = metadata.get("description")
    assert isinstance(description, str)
    assert len(description.strip()) > 0
    assert len(body.strip()) > 0


def test_primr_strategy_skill_declares_estimate_strategy() -> None:
    """primr-strategy skill frontmatter exposes estimate_strategy before generate_strategy."""
    metadata, body = parse_skill_file(SKILLS_DIR / "primr-strategy" / "SKILL.md")
    tools = metadata.get("tools", [])
    assert "estimate_strategy" in tools
    assert "generate_strategy" in tools
    assert tools.index("estimate_strategy") < tools.index("generate_strategy")
    assert "approval_token" in body


def test_shipped_host_metadata_files_parse() -> None:
    """All shipped host plugin and agent metadata manifests parse cleanly."""
    repo_root = SKILLS_DIR.parents[1]
    json_paths = (
        repo_root / "claude-code" / ".claude-plugin" / "plugin.json",
        repo_root / "claude-code" / ".mcp.json",
        repo_root / "agent-plugin" / "plugin.json",
        repo_root / "agent-plugin" / "mcp.json",
    )
    for path in json_paths:
        parsed = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(parsed, dict)

    yaml_paths = (
        repo_root / "claude-code" / "skills" / "primr-zero" / "agents" / "openai.yaml",
        repo_root / "agent-plugin" / "skills" / "primr-zero" / "agents" / "openai.yaml",
    )
    for path in yaml_paths:
        parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert isinstance(parsed, dict)
