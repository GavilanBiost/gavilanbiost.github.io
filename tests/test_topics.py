import unittest
from unittest.mock import patch

import topics


class Topics(unittest.TestCase):
    def test_cloud_and_search_share_one_vote_per_card(self):
        index = {"noticias": [
            {"url": "a", "title": "Nutrition, nutrición", "tags": ["nutrición", "Python"]},
            {"url": "b", "title": "Python y diabetes"},
            {"url": "c", "title": "Diabetes y nutrición"},
            {"url": "d", "title": "Nutrición y R"},
        ]}
        cloud = topics.index_topics(index)
        self.assertEqual(cloud, topics.index_topics(index))
        by_label = {item["label"]: item for item in cloud}
        for name, item in by_label.items():
            self.assertEqual(item["count"], sum(name in c["topics"] for c in index["noticias"]))
        self.assertEqual(by_label["nutrición"]["count"], 3)
        self.assertEqual(by_label["R"]["weight"], 0)
        self.assertEqual(by_label["Python"]["weight"], by_label["diabetes"]["weight"])
        self.assertLess(by_label["Python"]["weight"], by_label["nutrición"]["weight"])
        self.assertEqual(by_label["nutrición"]["weight"], 1)

    def test_article_body_and_word_boundaries(self):
        card = {"url": "/tutoriales/example.html", "title": "Ciencia y sociedad"}
        body = ("<nav>R</nav><article>r = 0.4. Imagen generada con IA.</article>"
                "<article>Aprendizaje automático. Mediterranean diet."
                "<script>HIDRIX</script></article><footer>IA</footer>")
        with patch("topics.Path.read_text", return_value=body):
            topics.index_topics({"tutoriales": [card]})
        self.assertEqual(card["topics"], ["machine learning", "nutrición", "dieta mediterránea"])

    def test_project_name_stays_searchable_but_out_of_cloud(self):
        cards = [{"url": url, "title": "HIDRIX", "tags": ["HIDRIX", "Python"]}
                 for url in ("a", "b")]
        cloud = topics.index_topics({"proyectos": cards})
        self.assertEqual([item["label"] for item in cloud], ["Python"])
        for card in cards:
            self.assertIn("HIDRIX", card["tags"])
            self.assertNotIn("HIDRIX", card["topics"])

    def test_short_terms_and_empty_cloud(self):
        self.assertEqual(topics.index_topics({}), [])
        paper = {"title": "RNA and social risk", "description": "Smith R, Taylor IA", "url": "a"}
        project = {"title": "IA", "tags": ["r"], "url": "b"}
        cloud = topics.index_topics({"publicaciones": [paper], "proyectos": [project]})
        self.assertEqual(paper["topics"], [])
        self.assertEqual(project["topics"], ["R", "IA"])
        self.assertEqual(topics.render_cloud(cloud).count('data-count="1"'), 2)
