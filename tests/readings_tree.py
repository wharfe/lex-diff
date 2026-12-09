"""Synthetic e-Gov trees for the staged-readings tests.

Built by hand rather than cut from data/raw, so version_view's extraction is
checked against a shape the test states, not against its own output.
"""


def _sentence(text: str) -> dict:
    return {"tag": "Sentence", "children": [text]}


def _paragraph(num: str | None, text: str) -> dict:
    node = {
        "tag": "Paragraph",
        "children": [{"tag": "ParagraphSentence", "children": [_sentence(text)]}],
    }
    if num is not None:
        node["attr"] = {"Num": num}
    return node


def _article(num: str, paragraphs: list) -> dict:
    children: list = [{"tag": "ArticleTitle", "children": [f"第{num}条"]}]
    for i, p in enumerate(paragraphs, start=1):
        if isinstance(p, tuple):
            children.append(_paragraph(p[0], p[1]))
        else:
            children.append(_paragraph(str(i), p))
    return {"tag": "Article", "attr": {"Num": num}, "children": children}


def make_tree(articles: dict, suppl: list | None = None) -> dict:
    """A law_full_text.

    articles: Article@Num -> paragraphs. A paragraph is its text (numbered by
    position) or a (Num or None, text) pair.
    suppl: dicts with amend_law_num, and optionally articles (Num -> list of
    sentences, one Paragraph each), paragraphs (Num -> list of sentences) and
    chapter (True puts the articles under a Chapter).
    """
    main = {
        "tag": "MainProvision",
        "children": [_article(n, ps) for n, ps in articles.items()],
    }
    body: list = [main]
    for block in suppl or []:
        arts = [
            {
                "tag": "Article",
                "attr": {"Num": n},
                "children": [_paragraph("1", s) for s in sentences],
            }
            for n, sentences in (block.get("articles") or {}).items()
        ]
        if block.get("chapter"):
            arts = [{"tag": "Chapter", "attr": {"Num": "1"}, "children": arts}]
        paras = [
            {
                "tag": "Paragraph",
                "attr": {"Num": n},
                "children": [
                    {"tag": "ParagraphSentence", "children": [_sentence(s) for s in sentences]}
                ],
            }
            for n, sentences in (block.get("paragraphs") or {}).items()
        ]
        body.append(
            {
                "tag": "SupplProvision",
                "attr": {"AmendLawNum": block["amend_law_num"]},
                "children": arts + paras,
            }
        )
    return {"tag": "Law", "children": [{"tag": "LawBody", "children": body}]}
