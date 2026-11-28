import duckdb

from wikipulse import db
from wikipulse.models import ContentUrls, Summary, UrlSet
from wikipulse.summaries import ensure_summaries


class FakeSummaryClient:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def fetch_summary(self, article: str, force: bool = False) -> Summary:
        del force
        self.calls.append(article)
        return Summary(
            type="standard",
            title=article.replace("_", " "),
            extract=f"Summary for {article}",
            content_urls=ContentUrls(
                desktop=UrlSet(page=f"https://en.wikipedia.org/wiki/{article}")
            ),
        )


def test_parallel_summaries_use_a_factory_per_worker() -> None:
    connection = duckdb.connect(":memory:")
    db.init_schema(connection)
    clients: list[FakeSummaryClient] = []

    def factory() -> FakeSummaryClient:
        client = FakeSummaryClient()
        clients.append(client)
        return client

    result = ensure_summaries(
        connection,
        FakeSummaryClient(),
        ["Alpha", "Beta", "Gamma", "Delta"],
        workers=2,
        client_factory=factory,
    )

    assert result == (4, 0)
    assert 1 <= len(clients) <= 2
    count = connection.execute("SELECT count(*) FROM article_meta").fetchone()
    assert count == (4,)


def test_summaries_are_fetched_once() -> None:
    connection = duckdb.connect(":memory:")
    db.init_schema(connection)
    client = FakeSummaryClient()

    first = ensure_summaries(connection, client, ["Alpha", "Beta"])
    second = ensure_summaries(connection, client, ["Alpha", "Beta"])

    assert first == (2, 0)
    assert second == (0, 0)
    assert client.calls == ["Alpha", "Beta"]
