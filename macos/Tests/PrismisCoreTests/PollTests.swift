import Foundation
import Testing

@testable import PrismisCore

/// A time on whole seconds, so it survives the daemon's text and the store's untouched.
func wholeSecond(_ date: Date) -> Date {
  Date(timeIntervalSince1970: date.timeIntervalSince1970.rounded(.down))
}

/// C3's daemon, whose clock runs an hour ahead of the Mac's. The operator last looked at `t`. Of the newest
/// five, in the daemon's published-first order, `a` and `b` were fetched after `t` and the other three
/// before; `a` and `b` were published long before `t`, so only their fetch times make them new. `b` holds
/// the newest fetch time.
struct LookFixture {
  let t: Date
  let a: Item
  let b: Item
  let rows: [Item]

  init(macNow: Date = Date()) {
    let t = wholeSecond(macNow).addingTimeInterval(3600 - 1800)
    self.t = t
    a = item(
      itemID(1), "A", kind: "vulnerability", fetched: t.addingTimeInterval(600),
      published: t.addingTimeInterval(-7200))
    b = item(
      itemID(2), "B", fetched: t.addingTimeInterval(1200), published: t.addingTimeInterval(-3600))
    let c = item(
      itemID(3), "C", fetched: t.addingTimeInterval(-600), published: t.addingTimeInterval(-650))
    let d = item(
      itemID(4), "D", fetched: t.addingTimeInterval(-1200), published: t.addingTimeInterval(-1250))
    let e = item(
      itemID(5), "E", fetched: t.addingTimeInterval(-1800), published: t.addingTimeInterval(-5000))
    rows = [c, d, b, e, a]
  }
}

@Suite struct PollTests {
  static let filters = [
    "priority": "high", "unread_only": "true", "view": "list", "sort_by": "date",
  ]

  // MARK: C2 — a fresh install's first poll starts quiet

  @Test func theFirstPollWithNoFileStartsQuietAndStoresTheNewestFetchTime() async throws {
    let server = try await FakeServer()
    defer { server.stop() }
    let f = wholeSecond(Date())
    // The newest fetch time is the third row's: the rows run newest published first.
    let offsets: [TimeInterval] = [-1200, -1800, 0, -600, -2400]
    let five = offsets.enumerated().map { n, offset in
      item(
        itemID(n + 1), "Item \(n + 1)", fetched: f.addingTimeInterval(offset),
        published: f.addingTimeInterval(-3600 - Double(n) * 60))
    }
    server.list(five)
    let file = try lastLookedFile(nil)

    let snapshot = await poller(server, store: file).poll()

    #expect(snapshot.failure == nil)
    #expect(snapshot.rows.map(\.item) == five)
    #expect(
      snapshot.rows.allSatisfy { !$0.isNew }, "rows marked new: \(snapshot.rows.filter(\.isNew))")
    #expect(snapshot.newCount == 0)
    #expect(IconState(snapshot: snapshot) == .quiet)
    #expect(
      sameInstant(storedTime(file), f), "the file holds \(String(describing: storedTime(file)))")
    // With no last look there is nothing to ask `since` about.
    let entries = server.requests.filter { $0.path == "/api/entries" }
    #expect(entries.map { $0.query["since"] } == [nil])
  }

  @Test func aFirstPollThatListsNothingLeavesTheFileAbsent() async throws {
    let server = try await FakeServer()
    defer { server.stop() }
    server.list([])
    let file = try lastLookedFile(nil)

    let snapshot = await poller(server, store: file).poll()

    #expect(snapshot.failure == nil)
    #expect(snapshot.checkedAt != nil)
    #expect(IconState(snapshot: snapshot) == .quiet)
    #expect(!FileManager.default.fileExists(atPath: file.path))
  }

  // MARK: C3 — the new count and the new rows come from fetch times after the last look

  @Test func aPollCountsTheItemsFetchedAfterTheLastLookAndMarksExactlyThoseRows() async throws {
    let fixture = LookFixture()
    let server = try await FakeServer()
    defer { server.stop() }
    server.list(fixture.rows)
    let file = try lastLookedFile(fixture.t)

    let snapshot = await poller(server, key: "K", store: file).poll()

    // Two entry listings, then the one services read.
    #expect(server.requests.map(\.path) == ["/api/entries", "/api/entries", "/api/services"])
    for request in server.requests {
      #expect(request.method == "GET")
      #expect(request.headers["x-api-key"] == "K")
    }
    let entries = server.requests.filter { $0.path == "/api/entries" }
    let newest = entries.filter { $0.query["since"] == nil }
    let since = entries.filter { $0.query["since"] != nil }
    #expect(newest.map(\.query) == [Self.filters.merging(["limit": "5"]) { $1 }])
    #expect(since.count == 1)
    var sinceQuery = try #require(since.first).query
    let mark = try #require(sinceQuery["since"])
    sinceQuery["since"] = nil
    #expect(sinceQuery == Self.filters.merging(["limit": "100"]) { $1 })
    #expect(sameInstant(DaemonTime.parse(mark), fixture.t), "since=\(mark)")

    #expect(snapshot.failure == nil)
    #expect(snapshot.newCount == 2)
    #expect(snapshot.rows.map(\.item) == fixture.rows)
    #expect(snapshot.rows.filter(\.isNew).map(\.id) == [fixture.b.id, fixture.a.id])
    #expect(IconState(snapshot: snapshot) == .new)
    // A poll never moves the last look; only opening the panel does.
    #expect(sameInstant(storedTime(file), fixture.t))
  }

  /// The daemon compares fetch times to `since` to the whole second, so a row fetched later in the second
  /// of the last look is neither counted nor marked.
  @Test func aRowFetchedInTheSameSecondAsTheLastLookIsNotNew() async throws {
    let server = try await FakeServer()
    defer { server.stop() }
    let t = wholeSecond(Date())
    let same = item(itemID(1), "Same second", fetched: t.addingTimeInterval(0.5))
    let next = item(itemID(2), "Next second", fetched: t.addingTimeInterval(1))
    server.list([same, next])
    let file = try lastLookedFile(t)

    let snapshot = await poller(server, store: file).poll()

    #expect(snapshot.newCount == 1)
    #expect(snapshot.rows.map(\.isNew) == [false, true])
  }

  // MARK: story-surfacing C19 — a story the daemon's ladder raised is new from its surfaced time

  /// A row fetched an hour before the last look and surfaced ten minutes after it: the daemon's `since`
  /// window lists it by its surfaced time, so the poll marks it new and counts it, and opening the panel
  /// stores its surfaced time as the last look.
  @Test func aRowSurfacedAfterTheLastLookIsNewAndItsSurfacedTimeIsStored() async throws {
    let server = try await FakeServer()
    defer { server.stop() }
    let t = wholeSecond(Date())
    let raised = item(
      itemID(1), "Raised", fetched: t.addingTimeInterval(-3600),
      surfaced: t.addingTimeInterval(600))
    let older = item(itemID(2), "Older", fetched: t.addingTimeInterval(-1800))
    server.list([raised, older])
    let file = try lastLookedFile(t)
    let p = poller(server, store: file)

    let snapshot = await p.poll()

    #expect(snapshot.failure == nil)
    #expect(snapshot.rows.map(\.isNew) == [true, false])
    #expect(snapshot.newCount == 1)
    #expect(IconState(snapshot: snapshot) == .new)

    await p.panelOpened(showing: snapshot)

    let stored = storedTime(file)
    #expect(
      sameInstant(stored, raised.surfacedAt),
      "stored \(String(describing: stored)), the surfaced time is \(String(describing: raised.surfacedAt))"
    )
  }

  // MARK: breaker-status-menubar C1 — a poll reads the breakers from the daemon's GET /api/services

  static let kindOpen = ServiceStatus(
    name: "kind", roles: ["kind"], state: "open", recoveryInSeconds: 3540)
  static let kindClosed = ServiceStatus(name: "kind", roles: ["kind"], state: "closed")
  static let openrouterClosed = ServiceStatus(
    name: "openrouter", roles: ["light"], state: "closed")
  static let claudeClosed = ServiceStatus(
    name: "claude", roles: ["compile", "condense"], state: "closed")
  /// The daemon's warning line for `kindOpen`.
  static let kindOpenLine =
    "OpenRouter out of credit or rate-limited, retrying in 59 min — "
    + "grouping, interest, content-type and injection checks paused"

  // breaker-plain-wording C11: the snapshot carries the daemon's warning lines beside the breakers.
  @Test func aPollKeepsTheBreakersNotClosedFromOneServicesRead() async throws {
    let server = try await FakeServer()
    defer { server.stop() }
    let t = wholeSecond(Date())
    let fresh = item(itemID(1), "Fresh", fetched: t.addingTimeInterval(600))
    let seen = item(itemID(2), "Seen", fetched: t.addingTimeInterval(-600))
    server.list([fresh, seen])
    server.answerServices(
      200,
      FakeServer.services(
        [Self.openrouterClosed, Self.kindOpen, Self.claudeClosed], warnings: [Self.kindOpenLine]))
    let log = RecordingLog()

    let snapshot = await poller(server, key: "K", store: try lastLookedFile(t), log: log).poll()

    #expect(snapshot.failure == nil)
    #expect(snapshot.rows.map(\.item) == [fresh, seen])
    #expect(snapshot.newCount == 1)
    #expect(snapshot.breakerWarnings == [Self.kindOpenLine])
    #expect(snapshot.breakers == [Self.kindOpen])
    #expect(IconState(snapshot: snapshot) == .circuitOpen)
    let reads = server.requests.filter { $0.path == "/api/services" }
    #expect(reads.count == 1)
    #expect(reads.first?.method == "GET")
    #expect(reads.first?.headers["x-api-key"] == "K")
    #expect(log.lines.contains("circuit not closed: kind (open)"), "\(log.lines)")
  }

  // MARK: breaker-status-menubar C4 — the icon leaves circuitOpen once every breaker is closed

  @Test func theIconLeavesCircuitOpenOnceEveryBreakerIsClosed() async throws {
    let server = try await FakeServer()
    defer { server.stop() }
    let t = wholeSecond(Date())
    server.list([item(itemID(1), "Fresh", fetched: t.addingTimeInterval(600))])
    server.answerServices(200, FakeServer.services([Self.kindOpen]))
    let p = poller(server, store: try lastLookedFile(t))

    let open = await p.poll()
    #expect(open.breakers == [Self.kindOpen])
    #expect(IconState(snapshot: open) == .circuitOpen)

    server.answerServices(
      200, FakeServer.services([Self.openrouterClosed, Self.kindClosed, Self.claudeClosed]))
    let closed = await p.poll()
    #expect(closed.breakers.isEmpty)
    #expect(closed.breakerWarnings.isEmpty)
    #expect(closed.newCount == 1)
    #expect(IconState(snapshot: closed) == .new)
  }

  /// A daemon older than data.warnings serves no warning line, and its breakers still take the icon.
  @Test func aDaemonServingNoWarningsStillTakesTheIcon() async throws {
    let server = try await FakeServer()
    defer { server.stop() }
    let t = wholeSecond(Date())
    server.list([item(itemID(1), "Fresh", fetched: t.addingTimeInterval(600))])
    let body =
      #"{"success": true, "message": "", "data": {"services": [{"name": "kind", "roles": ["kind"], "#
      + #""state": "open", "recovery_in_seconds": 3540}]}}"#
    server.answerServices(200, Data(body.utf8))

    let snapshot = await poller(server, store: try lastLookedFile(t)).poll()

    #expect(snapshot.breakers == [Self.kindOpen])
    #expect(snapshot.breakerWarnings.isEmpty)
    #expect(IconState(snapshot: snapshot) == .circuitOpen)
  }

  /// A failed services read shows no breaker, even one the last read found open, and says why in the log.
  @Test func aFailedServicesReadShowsNoBreakerAndIsLogged() async throws {
    let server = try await FakeServer()
    defer { server.stop() }
    let t = wholeSecond(Date())
    server.list([item(itemID(1), "Fresh", fetched: t.addingTimeInterval(600))])
    let log = RecordingLog()
    let p = poller(server, store: try lastLookedFile(t), log: log)

    let answers: [(Int, String)] = [
      (500, "services read failed: the daemon failed (HTTP 500); no breaker shown"),
      (0, "services read failed: daemon unreachable: "),
    ]
    for (status, line) in answers {
      server.answerServices(
        200, FakeServer.services([Self.kindOpen], warnings: [Self.kindOpenLine]))
      let open = await p.poll()
      #expect(open.breakers == [Self.kindOpen])
      #expect(open.breakerWarnings == [Self.kindOpenLine])

      server.answerServices(status, Data())
      let failed = await p.poll()

      #expect(failed.failure == nil)
      #expect(failed.breakers.isEmpty, "after \(status)")
      #expect(failed.breakerWarnings.isEmpty, "after \(status)")
      #expect(IconState(snapshot: failed) == .new)
      #expect(log.lines.contains { $0.hasPrefix(line) }, "no line starts \"\(line)\": \(log.lines)")
    }
  }
}
