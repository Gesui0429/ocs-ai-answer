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

题干只有一个名词或术语、没有选择选项或多个子题时，提示词要求按名词解释题处理，包括英文单词、缩写和英文术语短语。名词解释始终使用中文解释，可保留必要的英文术语。名词解释缓存使用新的格式版本，避免继续返回旧的英文答案。

模型没有返回可用答案时，接口会提示可能缺少表格或必要资料；失败结果不会写入题库缓存。题目引用表格但未提供数据时，应补充表格内容后再查询，不能根据题干编造数值。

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

### Linux 常驻部署

仓库提供 [systemd 用户服务](deploy/ocs-ai-answer.service)，默认目录为 ~/ocs-text-adaptation/ocs-ai-answer，监听 0.0.0.0:5000。如果安装在其他位置，修改服务中的 WorkingDirectory、EnvironmentFile 和 ExecStart。

先完成虚拟环境和 .env 配置，设置 AUTH_TOKEN 作为题库访问密码，然后执行：

```sh
mkdir -p ~/.config/systemd/user
cp deploy/ocs-ai-answer.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now ocs-ai-answer.service
sudo loginctl enable-linger "$USER"
curl --fail http://127.0.0.1:5000/health
```

服务在退出 SSH 后继续运行，并在 Linux 启动时启动。修改 .env 后执行 systemctl --user restart ocs-ai-answer.service；查看日志使用 journalctl --user -u ocs-ai-answer.service -n 50 --no-pager。/health 仅确认服务存活，AI_API_KEY 为空时仍无法生成答案。

## 配置

| 环境变量 | 默认值 | 用途 |
| --- | --- | --- |
| AI_BASE_URL | https://api.openai.com/v1 | 兼容 Chat Completions 的 API 基础地址 |
| AI_API_KEY | 空 | AI API 密钥，必须自行填写 |
| AI_MODEL | gpt-4o-mini | 模型名称 |
| AI_TEMPERATURE | 0.3 | 生成温度 |
| AI_REASONING_FORMAT | auto | 思考参数格式：auto / openai / deepseek / none |
| AI_REASONING_EFFORT | high | 思考强度；default 表示不指定，使用模型默认值 |
| AI_THINKING | auto | auto / enabled / disabled；关闭时 DeepSeek 使用 thinking，OpenAI 使用 reasoning_effort=none |
| AI_TOKEN_PARAMETER | auto | auto / max_tokens / max_completion_tokens |
| AI_TEMPERATURE_MODE | auto | auto / always / never；auto 省略不适用于思考模式的温度参数 |
| AI_EXTRA_BODY | {} | 额外的顶层请求参数，JSON 对象 |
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

## OpenAI 兼容模型接入

CLIProxyAPI 的 AI_BASE_URL 通常应填写 https://你的服务/v1，实际请求地址为 /v1/chat/completions。仅填写域名会请求 /chat/completions，可能返回 404；可用 /v1/models 验证路径及模型名称。DeepSeek 官方等支持根路径的接口仍按其文档填写。修改 .env 后需要重启服务。

所有模型都使用同一种 POST /chat/completions 请求格式：model、messages、stream:false，加上适用的 token 上限和思考参数。不使用 Responses API。AI_BASE_URL 可以填写 API 基础地址，也可以填写完整的 /chat/completions 地址。

auto 会识别现代 GPT / o 系列和 DeepSeek。旧模型或不明模型不默认发送思考参数；第三方 OpenAI 兼容接口可手动指定 AI_REASONING_FORMAT 和 AI_TOKEN_PARAMETER。模型名称必须填写供应商实际支持的 API ID，不会将展示名称自动替换为另一模型。

### GPT-6.2 Sol

```env
AI_BASE_URL=https://api.openai.com/v1
AI_API_KEY=你的密钥
AI_MODEL=gpt-6.2-sol
AI_REASONING_FORMAT=auto
AI_REASONING_EFFORT=high
AI_TOKEN_PARAMETER=auto
AI_TEMPERATURE_MODE=auto
AI_MAX_TOKENS_DEEP=16384
```

此配置发送 reasoning_effort:high 和 max_completion_tokens，不发送 temperature。token 预算包含模型思考和最终答案；思考模型建议从 16384 起调整预算。GPT-6.2 Sol / Astra 不接受 none，设置 disabled 时会报告配置错误，不会悄悄降低思考强度。

### DeepSeek-V4.1 Flash

```env
AI_BASE_URL=https://api.deepseek.com
AI_API_KEY=你的密钥
AI_MODEL=deepseek-flash
AI_REASONING_FORMAT=auto
AI_REASONING_EFFORT=high
AI_THINKING=auto
AI_MAX_TOKENS_DEEP=16384
```

官方 API ID 为 deepseek-flash。此配置发送 max_tokens、thinking:{type:enabled} 和 reasoning_effort:high，省略 temperature。DeepSeek 原生强度为 none / low / high / max；minimal 映射 low，medium / xhigh 映射 high，ultra 映射 max。关闭思考可设 AI_THINKING=disabled 或 AI_REASONING_EFFORT=none。

### 其他 OpenAI 兼容接口

```env
AI_BASE_URL=https://你的服务/v1
AI_API_KEY=你的密钥
AI_MODEL=供应商实际模型ID
AI_REASONING_FORMAT=openai
AI_REASONING_EFFORT=medium
AI_TOKEN_PARAMETER=max_tokens
AI_TEMPERATURE_MODE=never
AI_EXTRA_BODY='{"response_format":{"type":"json_object"}}'
```

只支持传统 Chat Completions 的模型可设 AI_REASONING_FORMAT=none；这表示不发送思考控制参数，模型自身的默认行为仍由供应商决定。支持的思考强度由具体模型决定，可以设置 default 使用模型默认值。

AI_EXTRA_BODY 的字段直接合并到 HTTP JSON 顶层，可传入 response_format、top_p 等供应商扩展；无需再套一层 SDK 的 extra_body。值为 null 时省略对应字段。model、messages、stream 和 token 上限使用专门配置，不能通过扩展参数覆盖。

解析时只读取 message.content 的最终文本，兼容字符串和文本块数组；不把 reasoning_content 当成最终答案。拒答、只有思考没有答案、截断和无效答案不写入缓存。改变模型或思考配置后，可用 /reload 重新生成已有缓存题目。

参数依据：[OpenAI Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)、[OpenAI Reasoning](https://developers.openai.com/api/docs/guides/reasoning)、[DeepSeek Thinking Mode](https://api-docs.deepseek.com/guides/thinking_mode)、[DeepSeek 模型名称](https://api-docs.deepseek.com/quick_start/pricing)。

## 接入 OCS 网页脚本

使用官方版 OCS 的用户，需要先安装本次修改版：[下载 ocs.common.user.js](https://github.com/Gesui0429/ocsjs/releases/download/ocs-5.8.1-text-20261210-r3/ocs.common.user.js)。这是基于 OCS 5.8.1 的文字题适配构建，包含完整文本填写和超时修改。

本次构建补充超星阅读理解中的简答编辑器、混合选择与简答子题，以及共用选项题。公共选项和子题会一起作为题干提取；答案按子题顺序返回数组，并校验数组长度。填写前检查每个子题的目标控件，不把答案拼进 CSS 选择器，也不会把部分匹配标记为整题完成。编辑器工具栏和旧答案不会作为子题内容发送。

在安装了 Tampermonkey 的浏览器中打开下载链接，确认安装；如果浏览器只下载文件，在 Tampermonkey 管理面板的“实用工具 → 从文件导入”中选择文件。停用旧的官方版 OCS，只启用一个版本；安装可能覆盖同名脚本，请检查管理面板中的安装状态。关闭旧的官方更新源，避免自动更新覆盖本次修改。刷新网课页面后，在“通用 → 全局设置”的外部题库配置中粘贴下面的 JSON。

将 [ocs-config.example.json](ocs-config.example.json) 的内容粘贴到 OCS 的外部题库配置。修改服务地址和 data.token，使其与 AUTH_TOKEN 一致。

配置中的 handler 会将后端错误显示为搜题错误，例如鉴权失败、AI API 404、超时或解析失败，避免静默返回空答案。更新服务后，需要重新复制题库配置到 OCS；已导入的配置不会自动同步。OCS 显示“完成”表示题目处理流程结束，具体填写结果应查看各题的搜题记录。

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
