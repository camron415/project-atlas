"""Offline checks for the short-card escape. No model calls."""

import early


def test_parse_and_match():
    spoken, question = early.parse_check("Sure. <check>price of the FlexFusion</check>")
    assert question == "price of the FlexFusion"
    assert "<check>" not in spoken
    assert early.same_question("price of the FlexFusion", "What is the price of the FlexFusion?")
    assert not early.same_question("price of the FlexFusion", "Tell me a story about the apartment.")
    assert not early.same_question("none", "What is the price of the FlexFusion?")
    print("early ok")


if __name__ == "__main__":
    test_parse_and_match()
