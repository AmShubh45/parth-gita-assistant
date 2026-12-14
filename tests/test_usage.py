from scripts.usage_report import summarize


def test_partial_cost_does_not_assume_free_timeouts():
    rows = [{"model":"a","status":"attempted"},{"model":"a","usage":{
        "promptTokenCount":1000,"candidatesTokenCount":20,"thoughtsTokenCount":5}}]
    assert "estimated_metered_usd" not in summarize(rows,{})["a"]
    assert summarize(rows,{"a":{"input":1,"output":4}})["a"] == {
        "attempts":2,"metered":1,"input":1000,"output":25,"estimated_metered_usd":"0.0011"}
