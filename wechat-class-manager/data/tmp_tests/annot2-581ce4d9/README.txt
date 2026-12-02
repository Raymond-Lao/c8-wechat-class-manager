1) 只填 gold_intent 列，可选值：submission, question, answer, discussion, announcement, resource, social, system
2) 拿不准就留空，不要猜（留空不会计入评估）
3) 不要把 predicted_intent 当参考答案——那样评估就没有意义了
4) 填完执行：python -m wcm.cli calibrate --import sample.csv --labels data/labels_real.jsonl
