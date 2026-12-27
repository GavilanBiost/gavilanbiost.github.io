import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import requests

import update_news as news


def article(url, title="Salud infantil", source="El Diario"):
    return dict(title=title, link=url, source=source,
                pub_date="23/12/2026", pub_dt=datetime(2026, 12, 23))


class NewsArchive(unittest.TestCase):
    def test_duplicates_and_distinct_outlets(self):
        google = article("https://news.google.com/rss/articles/abc", "Salud infantil - El Diario")
        direct = article("https://diario.es/salud")
        tracked = article("http://www.diario.es/salud/?utm_source=rss#top", "Otro título")
        bing = article("https://www.bing.com/news/apiclick.aspx?tid=1&url=https%3A%2F%2Fdiario.es%2Fsalud",
                       source="Bing News")
        other = article("https://otro.es/salud", source="Otro medio")
        items = [google, direct, tracked, bing, other]
        self.assertEqual(news.merge_news(items, []), [direct, other])

    def test_exclusions_and_query_ids(self):
        first = article("https://diario.es/?p=1")
        second = article("https://diario.es/?p=2", "Nutrición y salud")
        self.assertEqual(news.merge_news([first, second], []), [first, second])
        self.assertEqual(news.merge_news([first, second], ["nutricion"]), [first])

    @patch.object(news.home_data, "read_search_index", return_value={"noticias": [{"url": "https://medio.es/0"}]})
    def test_outage_and_repeated_updates_beyond_400(self, index):
        archive = [article(f"https://medio.es/{i}", f"Noticia {i}") for i in range(401)]
        provider = dict(name="RSS", rss_template="https://medio.es/rss", query_terms=["test"],
                        trusted_feed=True)
        with TemporaryDirectory() as tmp, patch.object(news, "ARCHIVE_FILE", Path(tmp) / "news.json"), \
                patch.object(news, "NEWS_PROVIDERS", [provider]), \
                patch.object(news, "MANUAL_NEWS_FILE", Path(tmp) / "manual.json"), \
                patch.object(news.requests, "get") as get:
            news.save_archive(archive[1:])
            with self.assertRaisesRegex(ValueError, "Faltan noticias"):
                news.fetch_news()
            get.assert_not_called()
            news.save_archive(archive)
            get.side_effect = requests.Timeout()
            self.assertEqual(news.fetch_news(), archive)
            get.side_effect = None
            get.return_value.content = b"<rss><item><title>Nueva</title><link>https://medio.es/nueva</link></item></rss>"
            merged = news.fetch_news()
            self.assertEqual(len(merged), 402)
            news.save_archive(merged)
            self.assertEqual(news.fetch_news(), merged)
            get.return_value.content = b"<invalid"
            self.assertEqual(news.fetch_news(), merged)

    def test_missing_or_corrupt_archive_stops_update(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "news.json"
            with patch.object(news, "ARCHIVE_FILE", path):
                with self.assertRaises(FileNotFoundError):
                    news.read_archive()
                for broken in ("[", "[]", "{}"):
                    path.write_text(broken, encoding="utf-8")
                    with self.assertRaises(ValueError):
                        news.read_archive()
