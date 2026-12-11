"""Integration tests for ContentSummarizer against the real LLM reply it was recorded on.

Each test's LLM calls are the production model's real replies, recorded once and
replayed by `local_pipeline_stub` under the `no_network` fixture (`recorded_llm`
marker). Re-record with PRISMIS_RECORD_LLM (see docs/architecture/boundaries.md).
"""

from pathlib import Path

import pytest
from conftest import LOCAL_LIGHT_SERVICE, configure_local_services
from prismis_daemon.summarizer import ContentSummarizer

# What the recordings' provider reported as the model; the summarizer's metadata
# carries it through unchanged.
RECORDED_MODEL = "openai/gpt-5.4-nano"

pytestmark = pytest.mark.usefixtures("no_network")


@pytest.fixture
def stub_service(local_pipeline_stub: str, isolated_xdg_env: Path) -> str:
    """The light-service name, pointed at `local_pipeline_stub`."""
    configure_local_services(isolated_xdg_env.parent, local_pipeline_stub)
    return LOCAL_LIGHT_SERVICE


@pytest.mark.recorded_llm
def test_summarizer_with_real_llm_extracts_all_fields(stub_service: str) -> None:
    """Test ContentSummarizer with real LLM API extracts all analysis fields.

    This test:
    - Initializes ContentSummarizer against the stub-served recording
    - Gets the production model's recorded real reply for that call
    - Verifies all fields extracted (summary, reading_summary, alpha_insights, patterns)
    """
    summarizer = ContentSummarizer(stub_service)

    # Test content about AI that should generate rich analysis
    content = """
    OpenAI has announced GPT-5, their most advanced language model yet. 
    The new model demonstrates remarkable improvements in reasoning, particularly 
    in mathematical problem-solving and logical deduction. Early benchmarks show 
    a 10x improvement in complex reasoning tasks compared to GPT-4.
    
    The model uses a new architecture called "Hierarchical Reasoning Networks" 
    that allows it to break down complex problems into smaller sub-problems, 
    solve them independently, and then synthesize the results. This approach 
    mirrors how human experts tackle difficult challenges.
    
    Additionally, GPT-5 features significantly reduced hallucination rates, 
    achieved through a novel training technique called "Verified Chain-of-Thought" 
    where the model learns to validate its own reasoning steps against a knowledge base.
    
    The implications for scientific research, software development, and education 
    are profound. Researchers are already using early access versions to accelerate 
    drug discovery and climate modeling efforts.
    """

    # The recorded real LLM reply
    result = summarizer.summarize_with_analysis(
        content=content,
        title="OpenAI Announces GPT-5 with Breakthrough Reasoning",
        url="https://example.com/gpt5-announcement",
        source_type="rss",
    )

    # Verify all fields are present and populated
    assert result is not None

    # Check summary is within length limit
    assert len(result.summary) <= 400
    assert len(result.summary) > 50  # Should have meaningful content

    # Check reading summary is comprehensive
    assert len(result.reading_summary) >= 2000
    assert "##" in result.reading_summary  # Should have markdown headers
    assert "Key Points" in result.reading_summary or "Summary" in result.reading_summary

    # Check alpha insights extracted
    assert len(result.alpha_insights) >= 5  # Should have multiple insights
    assert all(isinstance(insight, str) for insight in result.alpha_insights)

    # Check patterns identified
    assert len(result.patterns) >= 2  # Should identify some patterns
    assert all(isinstance(pattern, str) for pattern in result.patterns)

    # Check metadata
    assert result.metadata["model"] == RECORDED_MODEL
    assert result.metadata["content_length"] == len(content)
