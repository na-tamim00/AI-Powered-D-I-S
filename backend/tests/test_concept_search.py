from app.discovery.concepts import concept_query
from sqlalchemy import create_engine, text


def test_semantic_search_retrieves_finance_concepts_beyond_exact_words():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text("CREATE VIRTUAL TABLE sample USING fts5(content)"))
        connection.execute(text("INSERT INTO sample VALUES ('Vendor invoice ACME'), ('Buyer invoice ACME')"))
        statement = text("SELECT content FROM sample WHERE sample MATCH :query")
        assert connection.execute(statement, {"query": '"supplier" AND "ACME"'}).all() == []
        assert connection.execute(statement, {"query": concept_query("supplier ACME")}).scalars().all() == [
            "Vendor invoice ACME"
        ]
        assert connection.execute(statement, {"query": concept_query('supplier "* OR')}).all() == []
    engine.dispose()
