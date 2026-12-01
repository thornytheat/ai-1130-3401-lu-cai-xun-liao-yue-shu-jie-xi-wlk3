> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 铝材询料约束解析

挤压厂接单员用它处理含牌号和调质的铝型材询价短句，取得可交给报价员的备料约束单。区分牌号与调质，统一长度并保留疑义，目录匹配后给出报价或转技术复核的动作。

## 启动与演示

```bash
docker compose up -d --build --wait
docker compose exec -T app python -m alloy_query.cli qualify-inquiry --summary
docker compose exec -T app python -m alloy_query.cli qualify-inquiry --case exception --summary
docker compose exec -T app python -m alloy_query.cli review --case unclear
docker compose exec -T app python -m alloy_query.cli inspect phrase_spans
docker compose exec -T app pytest -q
```

- 接口文档 `http://127.0.0.1:18280/docs`


调用 `/api/scenarios/regular`、`/api/scenarios/exception` 或 `/api/scenarios/unclear` 取业务单据，将其中的 `values` 原样 POST 到 `/api/run`。单独执行阶段时，可在接口文档里查看阶段契约。

说不清的询单只标成 `clarify`、进不了库存检索，`review` 会把它整理成一张可直接回复客户的技术复核单：每项带原句出处可回原句对账，问题不出现原句没提过的规格，已确定项原样保留，一项不清整单退回。同一询单的多项待确认合并为一张单、客户一轮作答；补充后重跑只减不增，用 `review-compare` 核对。HTTP 对应 `/api/review` 与 `/api/review/compare`。

CLI 的 `--input` 支持 JSON 文件与标准输入 `-`。`--stop-at` 可以在任一阶段停算。可将完整输出保存到文件，再执行 `verify <决策单路径> --input <原单据路径>` 核对。

运行 `compare <原单据路径> <修订单据路径>` 可以得到变更阶段和业务交接动作。HTTP 可将两份单据作为 `original` 和 `amendment` 提交给 `/api/compare`。

[业务规格](docs/SPEC.md)
