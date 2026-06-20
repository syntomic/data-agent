from data_agent.config import Settings
from data_agent.eval.harness import EvalHarness


def test_eval_execution_accuracy(agent, warehouse):
    path = Settings().mdl_path.parent.parent / "eval" / "eval_set.json"
    report = EvalHarness(agent, warehouse).run_file(path)
    # Mini profile 目标:示例 eval set 全过(回归基线)
    assert report.execution_accuracy == 1.0, report.summary()
