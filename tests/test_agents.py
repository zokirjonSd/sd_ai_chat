

class TestStrippingIdentifiers:
    """IDs are hidden from the answer. Rows are not.

    A join table is every column an ID. Dropping rows that emptied turned nine
    real bonus packages into "you have none" -- a false answer produced by a
    presentation rule.
    """

    def test_id_columns_are_dropped(self):
        from src.agents.responder import strip_identifiers

        out = strip_identifiers([{"id": 1, "client_id": "d0_2", "name": "Ann"}])
        assert out == [{"name": "Ann"}]

    def test_a_row_of_nothing_but_ids_is_still_a_row(self):
        from src.agents.responder import strip_identifiers

        rows = [{"agent_id": "d0_1", "product_id": "d0_9"} for _ in range(9)]
        out = strip_identifiers(rows)
        assert len(out) == 9, "nine rows must never be reported as none"

    def test_row_count_is_never_reduced(self):
        from src.agents.responder import strip_identifiers

        rows = [{"id": 1}, {"id": 2, "total": 5}, {"uuid": "x"}]
        assert len(strip_identifiers(rows)) == len(rows)


class TestWhatTheSqlAgentSelects:
    def test_the_prompt_asks_for_names_rather_than_keys(self):
        from src.agents import prompts

        system = prompts.SQL_WRITER
        assert "Return names, not keys" in system
        assert "Select only what was asked" in system


class TestEmptyResults:
    """An empty result is still a question that deserves an answer.

    "Nothing found for your request" repeats the question back as a failure.
    The person asked whether a client has a photo; the answer is that they do
    not, named and stated.
    """

    def test_the_responder_is_told_to_answer_the_actual_question(self):
        from src.agents import prompts

        system = prompts.RESPONDER
        assert "is not an answer" in system
        assert "question gets a yes or a no" in system

    def test_the_sql_prompt_asks_for_a_left_join_on_existence_questions(self):
        from src.agents import prompts

        system = prompts.SQL_WRITER
        assert "LEFT JOIN" in system
        assert "no such X" in system
