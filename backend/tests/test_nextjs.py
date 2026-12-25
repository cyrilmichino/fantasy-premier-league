import json

from fpl_solver.sources.nextjs import flight_text, json_container_end


def test_flight_text_joins_chunks_in_order():
    first = json.dumps("hello ")[1:-1]
    second = json.dumps("world")[1:-1]
    html = (
        "<html><body><script>"
        f'self.__next_f.push([1,"{first}"])'
        f'self.__next_f.push([1,"{second}"])'
        "</script></body></html>"
    )

    assert flight_text(html) == "hello world"


def test_flight_text_skips_undecodable_chunks():
    good = json.dumps("kept")[1:-1]
    html = (
        "<html><body><script>"
        f'self.__next_f.push([1,"{good}"])'
        'self.__next_f.push([1,"\\u"])'
        "</script></body></html>"
    )

    assert flight_text(html) == "kept"


def test_json_container_end_ignores_brackets_in_strings():
    text = '{"a": "[not a bracket]", "b": 1}tail'
    end = json_container_end(text, 0)

    assert text[:end] == '{"a": "[not a bracket]", "b": 1}'
    assert json.loads(text[:end]) == {"a": "[not a bracket]", "b": 1}
