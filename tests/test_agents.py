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


class TestTheTableIsDrawnInCode:
    """Figures reach the screen without passing through a language model.

    The answering agent used to re-type every row as Markdown: the largest item
    on the token bill, the slowest step in the app, and the place transcription
    and rounding errors came from. It now writes the sentence only.
    """

    def test_several_records_become_a_table(self):
        from src.agents.responder import render_result

        out = render_result([{"name": "Ann", "total": 12}, {"name": "Bek", "total": 34}])
        assert out.splitlines() == [
            "| Name | Total |",
            "| --- | --- |",
            "| Ann | 12 |",
            "| Bek | 34 |",
        ]

    def test_one_column_becomes_a_list_not_a_one_column_table(self):
        from src.agents.responder import render_result

        rows = [{"name": n} for n in ("Ann", "Bek", "Cem", "Dil")]
        assert render_result(rows) == "- Ann\n- Bek\n- Cem\n- Dil"

    def test_a_result_small_enough_to_say_out_loud_gets_no_table(self):
        from src.agents.responder import render_result

        assert render_result([{"total": 42}]) == ""
        assert render_result([{"name": "Ann", "town": "Tashkent"}]) == ""
        assert render_result([]) == ""

    def test_a_ragged_result_keeps_every_column(self):
        """A column missing from the first row is still a column."""
        from src.agents.responder import render_result

        out = render_result([{"a": 1}, {"b": 2}, {"a": 3, "b": 4}])
        assert out.splitlines()[0] == "| A | B |"
        assert out.splitlines()[-1] == "| 3 | 4 |"

    def test_a_pipe_in_the_data_cannot_open_a_column(self):
        """ "paid | pending" is a value somebody typed, not a cell boundary."""
        from src.agents.responder import render_result

        out = render_result([{"a": "paid | pending", "b": 1}, {"a": "x", "b": 2}])
        for line in out.splitlines():
            assert line.count("|") - line.count(r"\|") == 3, line

    def test_a_newline_in_the_data_cannot_open_a_row(self):
        from src.agents.responder import render_result

        out = render_result([{"note": "one\ntwo", "n": 1}, {"note": "x", "n": 2}])
        assert len(out.splitlines()) == 4, "two records plus a header and a divider"

    def test_a_year_is_not_money(self):
        """`2024` must not render as `2,024`."""
        from src.agents.responder import _cell

        assert _cell(2024) == "2024"
        assert _cell(10_000) == "10,000"
        assert _cell(1234.5) == "1,234.50"

    def test_a_missing_value_is_shown_as_missing_rather_than_as_None(self):
        from src.agents.responder import _cell

        assert _cell(None) == "—"
