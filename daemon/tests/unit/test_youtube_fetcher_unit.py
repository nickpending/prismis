"""Unit tests for YouTubeFetcher logic functions."""

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from conftest import describing_yt_dlp_cmd
from prismis_daemon.fetchers.youtube import YouTubeFetcher
from prismis_daemon.models import ContentItem


def test_normalize_channel_url_with_handle() -> None:
    """Test channel URL normalization with @handle format."""
    fetcher = YouTubeFetcher()

    # Test @handle format
    url = "@LexClips"
    normalized = fetcher._normalize_channel_url(url)
    assert normalized == "https://www.youtube.com/@LexClips"

    # Test @handle with mixed case
    url = "@SomeChannel"
    normalized = fetcher._normalize_channel_url(url)
    assert normalized == "https://www.youtube.com/@SomeChannel"


def test_normalize_channel_url_bare_name() -> None:
    """Test channel URL normalization with bare channel names."""
    fetcher = YouTubeFetcher()

    # Test bare channel name
    url = "LexClips"
    normalized = fetcher._normalize_channel_url(url)
    assert normalized == "https://www.youtube.com/@LexClips"

    # Test channel name with numbers
    url = "TechChannel123"
    normalized = fetcher._normalize_channel_url(url)
    assert normalized == "https://www.youtube.com/@TechChannel123"


def test_normalize_channel_url_full_url() -> None:
    """Test channel URL normalization with full URLs."""
    fetcher = YouTubeFetcher()

    # Test full URL - should pass through
    url = "https://www.youtube.com/@SomeChannel"
    normalized = fetcher._normalize_channel_url(url)
    assert normalized == "https://www.youtube.com/@SomeChannel"

    # Test URL with /c/ format
    url = "https://www.youtube.com/c/ChannelName"
    normalized = fetcher._normalize_channel_url(url)
    assert normalized == "https://www.youtube.com/c/ChannelName"

    # Test URL without https
    url = "http://youtube.com/channel/UC123"
    normalized = fetcher._normalize_channel_url(url)
    assert normalized == "http://youtube.com/channel/UC123"


def test_parse_vtt_transcript_basic() -> None:
    """Test VTT transcript parsing removes headers and timestamps."""
    fetcher = YouTubeFetcher()

    vtt_content = """WEBVTT
Kind: captions
Language: en

00:00:00.000 --> 00:00:02.000
Hello world

00:00:02.000 --> 00:00:04.000
This is a test
"""

    result = fetcher._parse_vtt_transcript(vtt_content)
    assert result == "Hello world This is a test"


def test_parse_vtt_transcript_with_duplicates() -> None:
    """Test VTT transcript parsing removes duplicate lines."""
    fetcher = YouTubeFetcher()

    # YouTube often repeats lines in captions
    vtt_content = """WEBVTT

00:00:00.000 --> 00:00:02.000
This line appears once

00:00:02.000 --> 00:00:04.000
This line appears once

00:00:04.000 --> 00:00:06.000
This is different

00:00:06.000 --> 00:00:08.000
This is different
"""

    result = fetcher._parse_vtt_transcript(vtt_content)
    # Should remove consecutive duplicates
    assert result == "This line appears once This is different"


def test_parse_vtt_transcript_with_html_tags() -> None:
    """Test VTT transcript parsing removes HTML tags."""
    fetcher = YouTubeFetcher()

    vtt_content = """WEBVTT

00:00:00.000 --> 00:00:02.000
<b>Bold text</b> and <i>italic</i>

00:00:02.000 --> 00:00:04.000
Normal text with <00:00:03.500>timestamp tag
"""

    result = fetcher._parse_vtt_transcript(vtt_content)
    assert result == "Bold text and italic Normal text with timestamp tag"


def test_parse_vtt_transcript_with_cue_numbers() -> None:
    """Test VTT transcript parsing skips cue identifiers."""
    fetcher = YouTubeFetcher()

    vtt_content = """WEBVTT

1
00:00:00.000 --> 00:00:02.000
First subtitle

2
00:00:02.000 --> 00:00:04.000
Second subtitle
"""

    result = fetcher._parse_vtt_transcript(vtt_content)
    assert result == "First subtitle Second subtitle"


def test_parse_upload_date_valid() -> None:
    """Test parsing valid YouTube date format."""
    fetcher = YouTubeFetcher()

    # Test valid YYYYMMDD format
    date_str = "20240815"
    result = fetcher._parse_upload_date(date_str)
    assert result is not None
    assert result.year == 2024
    assert result.month == 8
    assert result.day == 15


def test_parse_upload_date_invalid() -> None:
    """Test parsing invalid date formats."""
    fetcher = YouTubeFetcher()

    # Test invalid format
    result = fetcher._parse_upload_date("2024-08-15")
    assert result is None

    # Test None input
    result = fetcher._parse_upload_date(None)
    assert result is None

    # Test empty string
    result = fetcher._parse_upload_date("")
    assert result is None

    # Test garbage input
    result = fetcher._parse_upload_date("notadate")
    assert result is None


def test_youtube_fetcher_yt_dlp_env_uses_the_daemon_own_python_module() -> None:
    """
    SC-5: the fetcher runs yt-dlp as `<this interpreter> -m yt_dlp`, not whatever
    `yt-dlp` resolves to first on PATH.
    BREAKS: `shutil.which("yt-dlp")` resolves to a separate `uv tool install
    yt-dlp` when one is on PATH ahead of the daemon's own venv, silently running
    an install with no curl-cffi extra regardless of what pyproject.toml declares.
    """
    fetcher = YouTubeFetcher()
    assert fetcher.yt_dlp_cmd == [sys.executable, "-m", "yt_dlp"]


def test_youtube_fetcher_yt_dlp_env_command_actually_runs(
    tmp_path,
) -> None:
    """
    SC-5: `<this interpreter> -m yt_dlp` is a real, runnable command in the
    daemon's own environment -- exercised through the real subprocess boundary
    with an outcome this test controls (--version makes no network call).
    """
    fetcher = YouTubeFetcher()

    result = subprocess.run(
        [*fetcher.yt_dlp_cmd, "--version"],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=tmp_path,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip()


def test_youtube_fetcher_yt_dlp_env_has_an_available_curl_cffi_impersonate_target(
    tmp_path,
) -> None:
    """
    SC-5's own acceptance clause: in the daemon's own environment,
    `python -m yt_dlp --list-impersonate-targets` lists at least one curl_cffi
    target as available. This is what the `[curl-cffi]` extra (daemon/pyproject.toml)
    is actually for -- gh #80 measured yt-dlp reporting "no impersonate target is
    available" and getting HTTP 429s without it. --list-impersonate-targets only
    probes locally-installed impersonation backends; it makes no network call.
    BREAKS: The wiring (running yt-dlp from this environment) could be correct
    while the extra that makes impersonation actually work is missing, unpinned,
    or broken by a future dependency bump -- gh #80's root cause would still be
    unfixed even though `--version` above runs fine.
    """
    fetcher = YouTubeFetcher()

    result = subprocess.run(
        [*fetcher.yt_dlp_cmd, "--list-impersonate-targets"],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=tmp_path,
    )

    assert result.returncode == 0, result.stderr
    curl_cffi_lines = [
        line for line in result.stdout.splitlines() if "curl_cffi" in line
    ]
    assert curl_cffi_lines, (
        f"expected at least one curl_cffi impersonate target line: {result.stdout!r}"
    )
    available = [line for line in curl_cffi_lines if "unavailable" not in line]
    assert available, (
        "SC-5: every curl_cffi impersonate target is unavailable -- the "
        f"[curl-cffi] extra is not actually working: {result.stdout!r}"
    )


def _video_fixture() -> dict:
    return {
        "title": "Already Readable Video",
        "url": "https://www.youtube.com/watch?v=already-readable",
        "upload_date": "20240815",
        "id": "already-readable",
        "view_count": 10,
        "duration": 60,
    }


def _recording_yt_dlp_cmd(marker_path) -> list[str]:
    """A real, runnable subprocess that records whether it was ever invoked --
    swapped in for the daemon's own yt-dlp command (a public field this fetcher
    builds at construction) so the proof runs through the real subprocess
    boundary rather than patching `_extract_transcript` itself."""
    script = f"open({str(marker_path)!r}, 'a').write('called\\n')"
    return [sys.executable, "-c", script]


def test_process_video_skip_known_readable_skips_transcript_download(tmp_path) -> None:
    """
    SC-4: a video whose external_id (its URL) is already stored readably skips
    the transcript download entirely -- the orchestrator's dedup filter drops the
    result either way.
    BREAKS: Threading known_readable_ids through fetch_content but not
    _process_video still shells out to yt-dlp for every already-readable video on
    every single cycle.
    """
    fetcher = YouTubeFetcher()
    marker = tmp_path / "invoked.marker"
    fetcher.yt_dlp_cmd = _recording_yt_dlp_cmd(marker)
    video = _video_fixture()

    result = fetcher._process_video(
        video, "source-uuid", known_readable_ids={video["url"]}
    )

    assert result is not None
    assert "No transcript available" in (result.content or "")
    assert not marker.exists(), (
        "SC-4: yt-dlp must not run at all for a video already stored readably"
    )


def test_process_video_without_skip_still_invokes_yt_dlp(tmp_path) -> None:
    """Companion to the skip test above: proves the recording command actually
    would have been invoked absent the skip, so the previous test's negative
    assertion is meaningful rather than vacuously true."""
    fetcher = YouTubeFetcher()
    marker = tmp_path / "invoked.marker"
    fetcher.yt_dlp_cmd = _recording_yt_dlp_cmd(marker)
    video = _video_fixture()

    fetcher._process_video(video, "source-uuid", known_readable_ids=set())

    assert marker.exists(), "the recording command should have run"


def test_handle_missing_transcript() -> None:
    """Test ContentItem creation for videos without transcripts."""
    fetcher = YouTubeFetcher()

    video = {
        "title": "Test Video",
        "url": "https://www.youtube.com/watch?v=test123",
        "upload_date": "20240815",
        "id": "test123",
        "view_count": 1000,
        "duration": 300,
    }

    source_id = "source-uuid-123"

    result = fetcher._handle_missing_transcript(video, source_id)

    # Verify ContentItem created correctly
    assert isinstance(result, ContentItem)
    assert result.source_id == source_id
    assert result.title == "Test Video"
    assert result.url == "https://www.youtube.com/watch?v=test123"
    assert result.external_id == "https://www.youtube.com/watch?v=test123"
    assert result.priority == "low"  # Should be low priority
    assert result.notes == "No transcript available"
    assert result.content is not None
    assert "No transcript available" in result.content
    assert result.published_at is not None
    assert result.fetched_at is not None


def test_to_content_item_with_transcript() -> None:
    """Test ContentItem creation with transcript and metadata."""
    fetcher = YouTubeFetcher()

    video = {
        "title": "Test Video with Transcript",
        "url": "https://www.youtube.com/watch?v=abc123",
        "upload_date": "20240815",
        "id": "abc123",
        "view_count": 5000,
        "duration": 600,
    }

    transcript = "This is the video transcript content."
    source_id = "source-uuid-456"

    result = fetcher._to_content_item(video, transcript, source_id)

    # Verify ContentItem fields
    assert isinstance(result, ContentItem)
    assert result.source_id == source_id
    assert result.title == "Test Video with Transcript"
    assert result.url == "https://www.youtube.com/watch?v=abc123"
    assert result.external_id == "https://www.youtube.com/watch?v=abc123"
    assert result.content == transcript
    assert result.published_at is not None
    assert result.fetched_at is not None

    # Verify metrics in analysis
    assert result.analysis is not None
    assert "metrics" in result.analysis
    metrics = result.analysis["metrics"]
    assert metrics["video_id"] == "abc123"
    assert metrics["view_count"] == 5000
    assert metrics["duration"] == 600


def _youtube_like_yt_dlp_cmd(tmp_path) -> list[str]:
    """A runnable stand-in for yt-dlp that behaves the way YouTube did for
    osZZjdMZVvA on 2026-09-30: the video's own English captions (en-orig) download,
    and the machine-translated "en" track fails with a 429, so yt-dlp exits
    non-zero after writing only the tracks that succeeded."""
    script = tmp_path / "fake_yt_dlp.py"
    script.write_text(
        "import sys\n"
        "args = sys.argv[1:]\n"
        "langs = args[args.index('--sub-lang') + 1].split(',')\n"
        "out = args[args.index('--output') + 1]\n"
        "vid = args[-1].split('v=')[1]\n"
        "if 'en-orig' in langs:\n"
        "    open(out.replace('%(id)s', vid).replace('%(ext)s', 'en-orig.vtt'), 'w')"
        ".write('WEBVTT\\n\\n00:00:00.000 --> 00:00:01.000\\noriginal english words\\n')\n"
        "if 'en' in langs:\n"
        "    sys.stderr.write('ERROR: Unable to download video subtitles for en: "
        "HTTP Error 429\\n')\n"
        "    sys.exit(1)\n"
    )
    return [sys.executable, str(script)]


def test_extract_transcript_uses_original_english_when_translation_is_rate_limited(
    tmp_path,
) -> None:
    """gh #80: a video whose "en" track is a translation got a 429 on every try and
    was stored without a transcript, though its own English captions (en-orig)
    downloaded fine. The fetcher asks for en-orig and reads it."""
    fetcher = YouTubeFetcher()
    fetcher.yt_dlp_cmd = _youtube_like_yt_dlp_cmd(tmp_path)

    result = fetcher._extract_transcript("https://www.youtube.com/watch?v=osZZjdMZVvA")

    assert result.text == "original english words"
    assert result.outcome == "extracted"


def test_refetch_transcript_re_runs_extraction_for_a_stored_video_url(
    tmp_path,
) -> None:
    """
    refetch-unreadable SC-2: refetch_transcript re-runs transcript extraction
    for a video URL already stored -- no channel discovery -- and returns the
    transcript text a fresh yt-dlp run finds.
    BREAKS: A refetch path that returns None unconditionally, or one that
    never actually invokes yt-dlp, would leave a recoverable stored video
    stuck at title_only forever.
    """
    fetcher = YouTubeFetcher()
    fetcher.yt_dlp_cmd = _youtube_like_yt_dlp_cmd(tmp_path)

    result = fetcher.refetch_transcript("https://www.youtube.com/watch?v=osZZjdMZVvA")

    assert result.text == "original english words"


def test_refetch_transcript_returns_no_text_when_still_unavailable(tmp_path) -> None:
    """Companion to the above: a video with no transcript file at all still
    returns a result with no text rather than raising, so the caller's
    is_readable check (not an exception) decides the still-title-only outcome."""
    fetcher = YouTubeFetcher()
    marker = tmp_path / "invoked.marker"
    fetcher.yt_dlp_cmd = _recording_yt_dlp_cmd(marker)

    result = fetcher.refetch_transcript(
        "https://www.youtube.com/watch?v=no-transcript-here"
    )

    assert result.text is None
    assert marker.exists(), "yt-dlp should have actually been invoked"


def _failing_yt_dlp_cmd(tmp_path, *, exit_code: int, stderr: str) -> list[str]:
    """A runnable stand-in for yt-dlp that writes no subtitle file, prints `stderr`
    and exits with `exit_code` -- the two ways a video ends up with no transcript."""
    script = tmp_path / "fake_yt_dlp_failing.py"
    script.write_text(
        f"import sys\nsys.stderr.write({stderr!r})\nsys.exit({exit_code})\n"
    )
    return [sys.executable, str(script)]


def test_extract_transcript_tells_a_429_from_a_video_with_no_subtitles(
    tmp_path,
) -> None:
    """
    title-only-reasons SC-3: a yt-dlp failure (HTTP 429) and a video with no
    subtitles are different outcomes -- the first is `fetch_failed` carrying
    yt-dlp's error, the second `empty`.
    BREAKS: Returning one outcome for "no transcript file" blames a rate limit on a
    video that has no captions, or the reverse, so the stored reason is wrong.
    """
    url = "https://www.youtube.com/watch?v=osZZjdMZVvA"
    fetcher = YouTubeFetcher()

    fetcher.yt_dlp_cmd = _failing_yt_dlp_cmd(
        tmp_path,
        exit_code=1,
        stderr="ERROR: Unable to download video subtitles for en: HTTP Error 429\n",
    )
    rate_limited = fetcher._extract_transcript(url)

    fetcher.yt_dlp_cmd = _failing_yt_dlp_cmd(tmp_path, exit_code=0, stderr="")
    no_subtitles = fetcher._extract_transcript(url)

    assert rate_limited.text is None
    assert rate_limited.outcome == "fetch_failed"
    assert "HTTP Error 429" in rate_limited.detail
    assert no_subtitles.text is None
    assert no_subtitles.outcome == "empty"


def test_process_video_stores_the_transcript_outcome_beside_metrics(tmp_path) -> None:
    """
    title-only-reasons SC-3: the item a fetcher builds carries `fetch_outcome` in
    its analysis next to `metrics`, for a transcript found and for a rate limit.
    BREAKS: Dropping the outcome at `_process_video` leaves the orchestrator merge
    nothing to carry into stored analysis.
    """
    fetcher = YouTubeFetcher()
    video = _video_fixture()

    fetcher.yt_dlp_cmd = _youtube_like_yt_dlp_cmd(tmp_path)
    found = fetcher._process_video(
        {**video, "url": "https://www.youtube.com/watch?v=osZZjdMZVvA"}, "src"
    )
    fetcher.yt_dlp_cmd = _failing_yt_dlp_cmd(
        tmp_path, exit_code=1, stderr="ERROR: HTTP Error 429: Too Many Requests\n"
    )
    limited = fetcher._process_video(video, "src")

    assert found is not None and found.analysis is not None
    assert found.analysis["fetch_outcome"] == {"outcome": "extracted", "detail": ""}
    assert "metrics" in found.analysis
    assert limited is not None and limited.analysis is not None
    assert limited.analysis["fetch_outcome"]["outcome"] == "fetch_failed"
    assert "429" in limited.analysis["fetch_outcome"]["detail"]
    assert "metrics" in limited.analysis


def _argv_recording_yt_dlp_cmd(tmp_path) -> tuple[list[str], Path]:
    """A stand-in for yt-dlp that records its argv as JSON and prints nothing."""
    record = tmp_path / "argv.json"
    script = tmp_path / "recording_yt_dlp.py"
    script.write_text(
        "import json, sys\n"
        f"open({str(record)!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
    )
    return [sys.executable, str(script)], record


def test_yt_dlp_never_reads_a_url_as_an_option(tmp_path) -> None:
    """gh #24: the URL is the last argument of both yt-dlp calls; one that starts
    with '-' would be parsed as an option (yt-dlp has --exec). An end-of-options
    marker right before it makes that impossible whatever the URL holds.
    BREAKS: without the '--' marker the recorded argv ends in the bare URL."""
    fetcher = YouTubeFetcher()
    fetcher.yt_dlp_cmd, record = _argv_recording_yt_dlp_cmd(tmp_path)

    fetcher._extract_transcript("--exec=touch-pwned")
    transcript_argv = json.loads(record.read_text())
    fetcher._discover_channel_videos("--exec=touch-pwned")
    discovery_argv = json.loads(record.read_text())

    for argv in (transcript_argv, discovery_argv):
        assert argv[-2:] == ["--", "--exec=touch-pwned"]


def test_refetch_transcript_puts_the_description_ahead_of_the_transcript(
    tmp_path: Path,
) -> None:
    """
    story-layout-fixes C15: a yt-dlp run that writes an English subtitle file and a
    .description file holding "About this video": refetch_transcript's text is
    "Description:\\nAbout this video\\n\\nTranscript:\\n" then the transcript; with a
    blank description file it is the transcript alone; with no subtitle file there is
    no text.
    BREAKS: a video's description -- its links, sponsors and summary -- never reaches
            the injection check, the interest ask or the writer.
    """
    url = "https://www.youtube.com/watch?v=vid1"
    fetcher = YouTubeFetcher()

    fetcher.yt_dlp_cmd = describing_yt_dlp_cmd(
        tmp_path, description="About this video\n"
    )
    described = fetcher.refetch_transcript(url)
    fetcher.yt_dlp_cmd = describing_yt_dlp_cmd(tmp_path, description="  \n\n")
    blank = fetcher.refetch_transcript(url)
    fetcher.yt_dlp_cmd = describing_yt_dlp_cmd(
        tmp_path, description="About this video\n", subtitles=False
    )
    no_subtitles = fetcher.refetch_transcript(url)

    assert described.text == (
        "Description:\nAbout this video\n\nTranscript:\nthe spoken words"
    )
    assert described.outcome == "extracted"
    assert blank.text == "the spoken words"
    assert no_subtitles.text is None
    assert no_subtitles.outcome == "empty"


def test_a_fetched_videos_content_opens_with_its_description(tmp_path: Path) -> None:
    """
    story-layout-fixes C16: channel discovery listing one video whose yt-dlp run
    writes a subtitle file and a .description file holding "About this video": the
    video's ContentItem from fetch_content has content starting with
    "Description:\\nAbout this video".
    BREAKS: the fetch loop stores the transcript alone, so only a refetched video
            carries its description.
    """
    fetcher = YouTubeFetcher()
    fetcher.yt_dlp_cmd = describing_yt_dlp_cmd(tmp_path, description="About this video")

    items = fetcher.fetch_content(
        {"url": "https://www.youtube.com/@SomeChannel", "id": "source-1"}
    )

    [item] = list(items)
    assert (item.content or "").startswith("Description:\nAbout this video")


def test_published_at_uses_the_exact_upload_timestamp_when_yt_dlp_gives_one() -> None:
    """yt-dlp's `upload_date` is a day (YYYYMMDD), so a video stamped from it alone
    lands at midnight UTC and reads as "20h ago" in the TUI by evening. Full
    extraction also returns `timestamp`, the exact upload second; the item takes it
    when present and falls back to the day only when it is missing."""
    fetcher = YouTubeFetcher()
    video: dict[str, Any] = {
        **_video_fixture(),
        "upload_date": "20261018",
        "timestamp": 1792339227,  # 2026-10-18T16:00:27+00:00
    }

    exact = fetcher._handle_missing_transcript(video, "source-1")
    assert exact is not None and exact.published_at is not None
    assert exact.published_at.isoformat() == "2026-10-18T16:00:27+00:00"

    item = fetcher._to_content_item(
        video, "a transcript", "source-1", {"outcome": "extracted", "detail": ""}
    )
    assert item.published_at is not None
    assert item.published_at.isoformat() == "2026-10-18T16:00:27+00:00"

    without_timestamp: dict[str, Any] = dict(video)
    without_timestamp["timestamp"] = None
    day_only = fetcher._handle_missing_transcript(without_timestamp, "source-1")
    assert day_only is not None and day_only.published_at is not None
    assert day_only.published_at.isoformat() == "2026-10-18T00:00:00+00:00"
