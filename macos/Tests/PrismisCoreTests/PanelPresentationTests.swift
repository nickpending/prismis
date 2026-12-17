import Foundation
import Testing

@testable import PrismisCore

@Suite struct PanelPresentationTests {
  /// The ten kinds the daemon's classifier names.
  static let daemonKinds = [
    "release", "experience", "question", "analysis", "news", "incident", "research",
    "vulnerability",
    "humor", "tutorial",
  ]

  // MARK: C6 — the header's count, 99+ past 99

  @Test(arguments: [(100, "99+"), (7, "7")])
  func theHeaderCountIsRenderedFromThePoll(_ listed: Int, _ label: String) async throws {
    let t = wholeSecond(Date())
    let fresh = (1...listed).map { n in
      item(itemID(n), "Item \(n)", fetched: t.addingTimeInterval(Double(n)))
    }
    let server = try await FakeServer()
    defer { server.stop() }
    server.list(fresh)

    let snapshot = await poller(server, store: try lastLookedFile(t)).poll()

    #expect(snapshot.newCount == listed)
    #expect(PanelPresentation.countLabel(snapshot.newCount) == label)
  }

  @Test func theCountIsTheNumberThroughNinetyNine() {
    #expect(PanelPresentation.countLabel(0) == "0")
    #expect(PanelPresentation.countLabel(99) == "99")
    #expect(PanelPresentation.countLabel(101) == "99+")
  }

  // MARK: C7 — tolerant items and their kind chips

  /// The list view as the daemon writes it, with a known kind, an unknown kind, no kind and no summary.
  static let listView = """
    {"success": true, "message": "Retrieved 4 content items", "data": {"total": 4, "query": null,
     "items": [
      {"id": "00000000-0000-4000-8000-000000000001", "title": "Known", "source_name": "r/netsec",
       "kind": "vulnerability", "analysis": {"kind": "vulnerability", "kind_confidence": 0.93},
       "summary": "A summary.", "fetched_at": "2026-10-27T10:00:00.123456+00:00",
       "published_at": "2026-10-27T09:00:00+00:00", "read": false, "priority": "high"},
      {"id": "00000000-0000-4000-8000-000000000002", "title": "Unknown", "source_name": "Feed",
       "kind": "zeitgeist", "analysis": {"kind": "zeitgeist"}, "summary": "Another.",
       "fetched_at": "2026-10-27T10:00:01+00:00", "published_at": null},
      {"id": "00000000-0000-4000-8000-000000000003", "title": "No kind", "source_name": null,
       "kind": null, "analysis": {}, "summary": "Third."},
      {"id": "00000000-0000-4000-8000-000000000004", "title": "No summary", "source_name": "Feed",
       "analysis": {"metrics": {}}, "fetched_at": "2026-10-27T10:00:02+00:00"}
     ]}}
    """

  @Test func everyItemDecodesAndEachKindGetsItsChip() async throws {
    let server = try await FakeServer()
    defer { server.stop() }
    let body = Data(Self.listView.utf8)
    server.reply = { _ in (200, body) }

    let snapshot = await poller(server, store: try lastLookedFile(nil)).poll()

    #expect(snapshot.failure == nil, "\(String(describing: snapshot.failure))")
    let items = snapshot.rows.map(\.item)
    #expect(items.map(\.title) == ["Known", "Unknown", "No kind", "No summary"])
    #expect(items.map(\.kind) == ["vulnerability", "zeitgeist", nil, nil])
    #expect(items.map(\.summary) == ["A summary.", "Another.", "Third.", nil])
    #expect(items.map(\.sourceName) == ["r/netsec", "Feed", nil, "Feed"])
    // Six fractional digits are read, to the millisecond.
    #expect(sameInstant(items[0].fetchedAt, Date(timeIntervalSince1970: 1_793_095_200.123)))
    #expect(sameInstant(items[0].publishedAt, Date(timeIntervalSince1970: 1_793_091_600)))
    #expect(items[1].publishedAt == nil)
    #expect(items[2].fetchedAt == nil)

    let chips = items.map { PanelPresentation.chip(for: $0.kind) }
    #expect(
      chips[0] == KindChip(label: "vulnerability", style: .tint(text: 0xFF6FA3, base: 0xFF0066)))
    #expect(chips[1] == KindChip(label: "zeitgeist", style: .neutral))
    #expect(chips[2] == nil)
    #expect(chips[3] == nil)
  }

  // MARK: menubar-story-view C1 — the story fields decode, leniently

  /// The list view with a five-source story, a lone item whose sources are null, an item from a daemon
  /// older than the story fields, and an odd row whose count and sources are both strings.
  static let storyListView = """
    {"success": true, "message": "Retrieved 4 content items", "data": {"total": 4, "query": null,
     "items": [
      {"id": "00000000-0000-4000-8000-000000000011", "title": "Story", "source_name": "Hacker News",
       "duplicate_count": 5, "duplicate_sources": ["Hacker News", "r/OpenAI", "r/ChatGPT",
       "Simon Willison", "Latent Space"]},
      {"id": "00000000-0000-4000-8000-000000000012", "title": "Lone", "source_name": "Feed",
       "duplicate_count": 1, "duplicate_sources": null},
      {"id": "00000000-0000-4000-8000-000000000013", "title": "Older daemon", "source_name": "Feed"},
      {"id": "00000000-0000-4000-8000-000000000014", "title": "Odd", "source_name": "Feed",
       "duplicate_count": "3", "duplicate_sources": "A, B, C"}
     ]}}
    """

  @Test func theStoryFieldsDecodeAndAnOddOneNeverFailsThePoll() async throws {
    let server = try await FakeServer()
    defer { server.stop() }
    let body = Data(Self.storyListView.utf8)
    server.reply = { _ in (200, body) }

    let snapshot = await poller(server, store: try lastLookedFile(nil)).poll()

    #expect(snapshot.failure == nil, "\(String(describing: snapshot.failure))")
    let items = snapshot.rows.map(\.item)
    #expect(items.map(\.title) == ["Story", "Lone", "Older daemon", "Odd"])
    #expect(items.map(\.duplicateCount) == [5, 1, 1, 1])
    #expect(
      items.first?.duplicateSources == [
        "Hacker News", "r/OpenAI", "r/ChatGPT", "Simon Willison", "Latent Space",
      ])
    #expect(items.dropFirst().map(\.duplicateSources) == [[], [], []])
  }

  // MARK: story-layout-display C14 — a row is titled by its display title

  /// The list view with a written story's lead, whose display title is its headline, and a row from a
  /// daemon older than the field, which sends its title alone.
  static let displayTitleListView = """
    {"success": true, "message": "Retrieved 2 content items", "data": {"total": 2, "query": null,
     "items": [
      {"id": "00000000-0000-4000-8000-000000000021", "title": "One member's article title",
       "display_title": "The story's headline", "source_name": "Feed"},
      {"id": "00000000-0000-4000-8000-000000000022", "title": "Older daemon", "source_name": "Feed"}
     ]}}
    """

  @Test func aRowIsTitledByItsDisplayTitleAndElseItsTitle() async throws {
    let server = try await FakeServer()
    defer { server.stop() }
    let body = Data(Self.displayTitleListView.utf8)
    server.reply = { _ in (200, body) }

    let snapshot = await poller(server, store: try lastLookedFile(nil)).poll()

    #expect(snapshot.failure == nil, "\(String(describing: snapshot.failure))")
    #expect(snapshot.rows.map(\.item.title) == ["The story's headline", "Older daemon"])
  }

  // MARK: menubar-story-view C2 — a story's count and its sources

  static func story(_ count: Int, _ sources: [String]) -> Item {
    Item(
      id: itemID(count), title: "Story", sourceName: sources.first, duplicateCount: count,
      duplicateSources: sources)
  }

  @Test func aMultiSourceStoryShowsItsCountAndItsFirstTwoSources() {
    let five = Self.story(
      5, ["Hacker News", "r/OpenAI", "r/ChatGPT", "Simon Willison", "Latent Space"])
    #expect(PanelPresentation.storyCount(of: five) == "×5")
    #expect(PanelPresentation.storySources(of: five) == "5 sources: Hacker News, r/OpenAI +3")

    let three = Self.story(3, ["A", "B", "C"])
    #expect(PanelPresentation.storyCount(of: three) == "×3")
    #expect(PanelPresentation.storySources(of: three) == "3 sources: A, B +1")

    let two = Self.story(2, ["A", "B"])
    #expect(PanelPresentation.storyCount(of: two) == "×2")
    #expect(PanelPresentation.storySources(of: two) == "2 sources: A, B")
  }

  @Test func aLoneItemShowsNoStoryText() {
    let one = Self.story(1, ["Feed"])
    #expect(PanelPresentation.storyCount(of: one) == nil)
    #expect(PanelPresentation.storySources(of: one) == nil)
    let older = item(itemID(1), "Older daemon")
    #expect(PanelPresentation.storyCount(of: older) == nil)
    #expect(PanelPresentation.storySources(of: older) == nil)
  }

  /// story-badge-count C5: the count is the story's members and is shown whole, the names are its feeds,
  /// and the +k counts the feeds not named, never the members.
  @Test func aStoryWithMoreMembersThanFeedsKeepsTheCountAndCountsTheUnnamedFeeds() {
    let wide = Self.story(36, ["A", "B", "C", "D", "E", "F"])
    #expect(PanelPresentation.storyCount(of: wide) == "×36")
    #expect(PanelPresentation.storySources(of: wide) == "36 sources: A, B +4")

    let oneFeed = Self.story(3, ["r/cybersecurity"])
    #expect(PanelPresentation.storyCount(of: oneFeed) == "×3")
    #expect(PanelPresentation.storySources(of: oneFeed) == "3 sources: r/cybersecurity")

    let noNames = Self.story(3, [])
    #expect(PanelPresentation.storyCount(of: noNames) == "×3")
    #expect(PanelPresentation.storySources(of: noNames) == "3 sources")
  }

  @Test func eachKindTheDaemonNamesHasItsOwnTint() {
    let styles = Self.daemonKinds.map { PanelPresentation.chip(for: $0)?.style }
    for (kind, style) in zip(Self.daemonKinds, styles) {
      guard case .tint = style else {
        Issue.record("\(kind) gets \(String(describing: style)), not its own tint")
        continue
      }
    }
    let distinct = Set(styles.map { String(describing: $0) })
    #expect(distinct.count == Self.daemonKinds.count, "\(styles)")
  }

  @Test func anEmptyKindGetsNoChip() {
    #expect(PanelPresentation.chip(for: "") == nil)
  }

  // MARK: Ages

  @Test func agesReadInTheLargestWholeUnit() {
    let now = Date(timeIntervalSince1970: 1_793_095_200)
    let cases: [(TimeInterval, String)] = [
      (0, "now"), (59, "now"), (60, "1m"), (4 * 60 + 59, "4m"), (3600, "1h"),
      (2 * 3600 + 1800, "2h"),
      (86400, "1d"), (3 * 86400 + 7200, "3d"),
      // A daemon clock ahead of the Mac's gives a time in the future: it reads as now.
      (-3600, "now"),
    ]
    for (back, label) in cases {
      #expect(PanelPresentation.ago(now.addingTimeInterval(-back), now: now) == label, "\(back)s")
    }
    #expect(
      PanelPresentation.checkedLabel(now.addingTimeInterval(-30), now: now) == "checked just now")
    #expect(
      PanelPresentation.checkedLabel(now.addingTimeInterval(-240), now: now) == "checked 4m ago")
  }

  @Test func aRowsAgeIsFromItsPublishedTimeElseItsFetchedTime() {
    let now = Date(timeIntervalSince1970: 1_793_095_200)
    let both = item(
      itemID(1), "Both", fetched: now.addingTimeInterval(-240),
      published: now.addingTimeInterval(-7200))
    let fetchedOnly = item(itemID(2), "Fetched", fetched: now.addingTimeInterval(-240))
    #expect(PanelPresentation.age(of: both, now: now) == "2h")
    #expect(PanelPresentation.age(of: fetchedOnly, now: now) == "4m")
    #expect(PanelPresentation.age(of: item(itemID(3), "Neither"), now: now) == nil)
  }

  // MARK: The icon

  @Test func aRefusedConfigDimsTheIconWhateverTheCount() {
    var snapshot = PollSnapshot()
    snapshot.newCount = 3
    #expect(IconState(snapshot: snapshot) == .new)
    #expect(IconState(snapshot: snapshot, configRefused: true) == .failed)
    #expect(IconState(snapshot: PollSnapshot(), configRefused: true) == .failed)
  }

  // MARK: breaker-status-menubar C3 — a failed poll or a refused config outranks a breaker

  @Test func anOpenBreakerTakesTheIconUnlessThePollFailedOrTheConfigWasRefused() {
    var snapshot = PollSnapshot()
    snapshot.newCount = 3
    snapshot.breakers = [
      ServiceStatus(name: "kind", roles: ["kind"], state: "open", recoveryInSeconds: 3540)
    ]
    #expect(IconState(snapshot: snapshot) == .circuitOpen)
    #expect(IconState(snapshot: snapshot, configRefused: true) == .failed)
    snapshot.failure = .serverError(500)
    #expect(IconState(snapshot: snapshot) == .failed)
  }
}
