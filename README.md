# OCS AI 文字题库

为 OCS 网页脚本版提供兼容 OpenAI Chat Completions API 的文字题库服务，支持 SQLite 缓存和可选联网搜索。以 OCS 5.8.1 为基线，不处理图片题。

## 题型与答案

| 题型 | AI 输出 | 返回 OCS 的格式 |
| --- | --- | --- |
| 单选 | 选项字母 | 对应选项文本 |
| 多选 | 选项字母数组 | 选项文本的 JSON 数组字符串 |
| 判断 | 正确 / 错误 | 正确 / 错误，兼容反向排列的判断选项 |
| 填空 | 单空字符串、多空有序数组 | 字符串或 JSON 数组字符串 |
| 简答、问答、名词解释、论述 | 完整答案字符串 | 纯文本，保留换行 |
| 计算、分录 | 步骤、结果及单位 | 纯文本 |
| 编程 | 源码字符串 | 原始源码，不使用 Markdown 代码围栏 |
| 连线 | 按左侧顺序排列的右侧标识数组 | JSON 数组字符串 |
| 完形填空、阅读理解、共用选项 | 按子题顺序排列的答案数组 | JSON 数组字符串 |

简答及其他主观题提示词明确要求“不使用 Markdown 文本”。AI 未遵守时会清除常见标题、加粗和代码围栏，编程题保留源码。主观题不会只截取最后一行。

复合题只有在 OCS 能提取完整题干、子题和候选项并有对应填写逻辑时才可自动填写。后端支持其答案格式；这不代表所有平台、页面、编辑器都已实测。图片、缺失资料以及无法确定答案的题目不应猜测。

## 启动

需要 Python 3.10+：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
# 编辑 .env，填写 AI_BASE_URL、AI_API_KEY、AI_MODEL
.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 5000
```

本机使用可将监听地址设为 127.0.0.1。服务不会自动配置 API Key。

## 配置

| 环境变量 | 默认值 | 用途 |
| --- | --- | --- |
| AI_BASE_URL | https://api.openai.com/v1 | 兼容 Chat Completions 的 API 基础地址 |
| AI_API_KEY | 空 | AI API 密钥，必须自行填写 |
| AI_MODEL | gpt-4o-mini | 模型名称 |
| AI_TEMPERATURE | 0.3 | 生成温度 |
| AI_MAX_TOKENS_DEEP | 4096 | 每次回复上限，截断时重试并提高至最多 32768 |
| AI_TIMEOUT | 60 | 单次 AI HTTP 请求超时，秒 |
| AI_MAX_RETRIES | 3 | 最多请求次数 |
| QUERY_TIMEOUT | 240 | 整道题的 AI 流程总超时，含搜索、重试，秒 |
| WEB_SEARCH | true | 是否联网搜索 |
| WEB_SEARCH_TIMEOUT | 15 | 联网搜索等待上限，秒 |
| AUTH_TOKEN | 空 | 题库访问密码，空则不校验 |
| DATABASE_PATH | ./data/questions.db | SQLite 文件路径，父目录自动创建 |
| DEBUG | false | 调试日志 |

超时应满足 QUERY_TIMEOUT 小于 OCS 搜题超时。修改后的 OCS 默认为 300 秒，可在“通用 → 全局设置 → 高级设置 → 搜题最大耗时”中调整，最大 600 秒；原来保存的默认值 120 秒自动迁移至 300 秒，其他自定义值继续保留。

## 接入 OCS 网页脚本

将 [ocs-config.example.json](ocs-config.example.json) 的内容粘贴到 OCS 的外部题库配置。修改服务地址和 data.token，使其与 AUTH_TOKEN 一致。

配置使用 GM_xmlhttpRequest 和 responseType: json。若后端与浏览器不在同一台设备，把 localhost 换成浏览器可访问的服务器地址，并在脚本管理器中允许访问该地址。全域名通用版用户脚本已包含 @connect *。

新增的 question_type 保留平台原始题型，如 cx:2 表示超星简答；blank_count 表示已知的答题框数量。后端也接受旧版只包含 title/options/type 的请求。使用旧配置时无法获得新增题型信息或完整文本标记，建议更新配置。

响应解析器返回第三项 extra_data.preserve_text。修改后的 OCS 在单个主观题答题框中据此保留完整文本，避免将 C#、分号或其他正文符号误当作填空分隔符。填空数组仍使用原有解析流程。

## HTTP API

GET 和 POST /query 查询答案，优先使用缓存；GET 和 POST /reload 强制重新生成并写入缓存。POST 使用 JSON 请求体；GET 参数为：

- title：题目标题，必填。
- options：选项或子题文本，以换行分隔。
- type：OCS 通用类型或本项目的具体题型。
- question_type：原始平台类型，选填。
- blank_count：答题框数量，0 表示未知，允许 0–100。
- token：与 AUTH_TOKEN 一致，启用鉴权时必填。

成功响应示例：

```json
{
  "code": 0,
  "data": {
    "question": "简述原因",
    "answer": "一、原因\n完整答案。\n二、结论\n结论内容。",
    "type": "short_answer",
    "answer_format": "text"
  },
  "msg": "success (ai)"
}
```

answer_format 为 text、choice 或 json。answer 始终是字符串，兼容 OCS。状态码：0 成功，1 鉴权失败，2 AI 请求失败或超时，3 答案解析失败，4 标题为空。参数类型错误返回 HTTP 422。

GET /health 检查存活，GET /stats 查看缓存统计。

## 缓存与并发

每道题单独调用 AI，不批量合并。OCS 默认 1 个搜题线程，可调整为 2–3 个同时请求。相同题目、题型、选项和答题框数量复用缓存；同时到达的相同请求共享一次生成。

缓存指纹包含格式版本、题干、规范化题型、选项顺序和答题框数量。升级后不复用旧解析器生成的答案，原有数据库记录仍保留。空答案、解析失败和被截断的答案不写入缓存。

HTTP 401 等永久错误立即返回；408、429、5xx 和网络错误在总超时内重试。

## 检查与构建

后端测试使用模拟 AI，不消耗真实 API 额度：

```sh
.venv/bin/python -m unittest discover -s tests -v
```

OCS 的修改仅涉及题型/子题信息传递、完整文本填写和超时设置。构建网页脚本：

```sh
pnpm install --frozen-lockfile
pnpm exec tsc -p packages/utils
pnpm exec tsc -p packages/core
pnpm exec tsc -p packages/scripts
pnpm test
npm run build
```

安装 dist/ocs.user.js 或 dist/ocs.common.user.js。生成的 lib、dist、node_modules 不提交到 Git。
