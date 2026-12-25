#   Copyright 2026 NEC Corporation
#
#   Licensed under the Apache License, Version 2.0 (the "License");
#   you may not use this file except in compliance with the License.
#   You may obtain a copy of the License at
#
#       http://www.apache.org/licenses/LICENSE-2.0
#
#   Unless required by applicable law or agreed to in writing, software
#   distributed under the License is distributed on an "AS IS" BASIS,
#   WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#   See the License for the specific language governing permissions and
#   limitations under the License.

"""
Amazon Bedrock Converse API 用の変換処理

Bedrock上のClaude以外のモデル(OpenAI GPT・gpt-oss、Nova、Grok、Kimi等)は、Anthropic Messages形式のInvokeModelでは
呼び出せないため、Bedrockのモデル共通API(Converse API)で呼び出す。Claudeは、従来どおりInvokeModelで呼び出す。このモジュールは、正規形(Anthropic Messages形式)と
Converse APIの形式の相互変換を、AWSへの接続なしの関数として持つ。
実際の呼び出し(クライアント・認証・エラー変換)は、bedrock_invoke.pyのプロバイダーが行う。

実機(ap-northeast-1)で確認した、これらのモデルの特性:
  - 共通: ツール利用(toolUse / toolResult / toolChoice: auto)、並列ツール呼び出しに対応している
  - 共通: 応答のcontentに、思考過程(reasoningContent)が含まれることがある(正規形には含めない)
  - 共通: 空文字のtextブロックは拒否される。文書(document)のブロックはValidationExceptionで拒否される
  - Nova(amazon.nova-*)・Grok(xai.*)・Kimi(moonshotai.*)・Ergo(amazon.ergo-*)も、同じ条件でConverse APIが使える。
    画像・文書・cachePointの対応はモデルごとに違う(UNSUPPORTED_BLOCK_RULESを参照)
  - gpt-oss(openai.gpt-oss-20b-1:0 / 120b): 入力は文字列のみ(画像も拒否される)。cachePointは付けるとAccessDeniedExceptionでリクエスト全体が拒否される
  - GPT本体(global.openai.gpt-5.4 ~ gpt-6.3-astra等。推論プロファイルで呼ぶ): 画像は受け付ける。
    cachePointは、gpt-5.4 / gpt-5.5ではAccessDeniedExceptionで拒否される(それ以外は受け付ける)
  - 以上から、cache_controlはすべて取り除く(cachePointに対応しないモデルがあるため)

Conversion for the Amazon Bedrock Converse API.

Models on Bedrock other than Claude (OpenAI GPT / gpt-oss, Nova, Grok, Kimi, etc.) cannot be called with InvokeModel
in the Anthropic Messages format, so they are called through Bedrock's model-agnostic API (the Converse API).
Claude is called with InvokeModel as before. This module holds the conversion between
the canonical form (Anthropic Messages format) and the Converse API format as functions that need no AWS connection.
The actual call (client, authentication, error conversion) is done by the provider in bedrock_invoke.py.
"""

import base64
import re
from typing import Optional

from services.ai_assistant.providers.base import CompletionResult, Usage

import globals

# InvokeModel(Anthropic Messages形式)で呼び出すモデルのプロバイダー名(モデルIDの"<プロバイダー>.<モデル名>"の前半)。
# これ以外のモデル(OpenAI GPT・gpt-oss、Nova、Grok、Kimi等)は、Converse APIで呼び出す。
# Provider names (the "<provider>" of "<provider>.<model name>" in the model ID) of the models called via InvokeModel
# in the Anthropic Messages format. All other models (OpenAI GPT / gpt-oss, Nova, Grok, Kimi, etc.) are called via the Converse API.
INVOKE_MODEL_PROVIDERS = frozenset({"anthropic"})

# モデルが受け付けない、contentブロックの種類のルール(実機で確認したもの)。該当するルールの和集合が、受け付けない種類になる。
# 受け付けないブロックは、履歴(過去のターン)では読めない旨の注記に置き換える。
# ここに無いモデルは、すべての種類を受け付けるものとして、そのまま送る(受け付けない場合は、モデルのエラーで利用者に伝える)。
#   (プロバイダー名, モデル名の接頭辞(空のタプルは、そのプロバイダーのすべてのモデル), 受け付けない種類)
# Rules for the content block types the model does not accept (confirmed on the real models). The union of the matching rules applies.
# Unsupported blocks in the history (past turns) are replaced with a note that they cannot be read.
# Models not listed here are assumed to accept every type and are sent as-is (the model's error tells the user if they do not).
#   (provider name, model name prefixes (an empty tuple means all models of the provider), unsupported block types)
UNSUPPORTED_BLOCK_RULES = (
    ("openai", (), frozenset({"document"})),
    ("openai", ("gpt-oss-",), frozenset({"image"})),
    ("xai", (), frozenset({"document"})),
    ("moonshotai", (), frozenset({"document"})),
    ("amazon", ("ergo-",), frozenset({"image", "document"})),
)

# モデルIDの先頭に付くことがあるプロバイダー名(リージョン接頭辞と区別して、モデル名にドットを含むモデルを正しく分解するため)
# Provider names that appear in model IDs (to split model IDs whose model name contains dots, e.g. gpt-5.4, apart from the region prefix)
KNOWN_MODEL_PROVIDERS = frozenset({
    "anthropic", "openai", "amazon", "meta", "mistral", "cohere", "ai21", "deepseek", "google", "qwen", "writer",
    "xai", "zai", "moonshotai", "moonshot", "twelvelabs", "minimax", "nvidia",
})

# 注記の対象(ブロックの種類 -> 注記に入れる名称)
# Blocks to be replaced -> the noun used in the note
_UNSUPPORTED_BLOCK_NOUNS = {"image": "images", "document": "documents"}

# 添付を置き換える注記(LLM向けのため英語固定)
# Notes that replace attachments (fixed in English since they are for the LLM)
_ATTACHMENT_OMITTED_NOTE = "[Attachment omitted: this model cannot read {kind}.{title}]"

# toolUse.name に使える文字と長さ(Converse APIの制約: [a-zA-Z0-9_-]+、1〜64文字)
# Characters and length allowed in toolUse.name (Converse API constraint: [a-zA-Z0-9_-]+, 1 to 64 characters)
_TOOL_NAME_INVALID_CHARS = re.compile(r"[^a-zA-Z0-9_-]")
_TOOL_NAME_MAX_LENGTH = 64
_TOOL_NAME_FALLBACK = "unknown_tool"
# モデルの出力形式(gpt-ossのharmony形式)の特殊トークンの開始("<|channel|>"等)。モデルの出力から漏れて、ツール名の末尾に付くことがある
# Start of the special tokens of the model's output format (gpt-oss harmony format; "<|channel|>", etc.), which may leak into the end of a tool name
_SPECIAL_TOKEN_START = "<|"

_IMAGE_FORMATS = {
    "image/png": "png",
    "image/jpeg": "jpeg",
    "image/jpg": "jpeg",
    "image/gif": "gif",
    "image/webp": "webp",
}

_DOCUMENT_FORMATS = {
    "application/pdf": "pdf",
    "text/csv": "csv",
    "application/msword": "doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.ms-excel": "xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "text/html": "html",
    "text/plain": "txt",
    "text/markdown": "md",
}


# ---------------------------------------------------------------------------
# モデルの判定 / Model detection
# ---------------------------------------------------------------------------
def split_model_id(model_id: Optional[str]) -> tuple:
    """
    モデルID(または推論プロファイルID)を、(プロバイダー名, モデル名)に分ける

    "<プロバイダー>.<モデル名>" または "<リージョン>.<プロバイダー>.<モデル名>" の形式を想定する。
    モデル名にドットを含むモデル(例: global.openai.gpt-5.4)があるため、既知のプロバイダー名を探して分ける。
    既知のプロバイダー名が無い場合は、最後のドットで分ける(最後から2番目の要素がプロバイダー)。
    UI(ai_assistant_setting.jsのgetModelFamily)と同じ規則。

    Split a model ID (or inference profile ID) into (provider name, model name).
    Model names may contain dots (e.g. global.openai.gpt-5.4), so a known provider name is searched for.
    If none is found, the ID is split at the last dot.
    """
    parts = str(model_id or "").split(".")
    for index, part in enumerate(parts[:-1]):
        if part in KNOWN_MODEL_PROVIDERS:
            return part, ".".join(parts[index + 1:])

    if len(parts) >= 2:
        return parts[-2], parts[-1]
    return "", parts[0]


def get_model_provider(model_id: Optional[str]) -> str:
    """
    モデルID(または推論プロファイルID)から、プロバイダー名を取り出す

    例: openai.gpt-oss-20b-1:0 -> openai、global.anthropic.claude-opus-5 -> anthropic、global.openai.gpt-5.4 -> openai

    Extract the provider name from a model ID (or inference profile ID).
    """
    return split_model_id(model_id)[0]


def is_converse_model(model_id: Optional[str]) -> bool:
    """
    Converse APIで呼び出すモデルか(Falseの場合は、Anthropic Messages形式のInvokeModelで呼び出す)

    Claude(anthropic)以外のモデルは、Converse APIで呼び出す。プロバイダー名が取り出せない場合は、従来どおりInvokeModelで呼び出す。

    Whether the model is called via the Converse API (if False, it is called via InvokeModel in the Anthropic Messages format).
    Every model other than Claude (anthropic) is called via the Converse API. If the provider name cannot be extracted,
    InvokeModel is used as before.
    """
    provider = get_model_provider(model_id)
    return bool(provider) and provider not in INVOKE_MODEL_PROVIDERS


def get_unsupported_block_types(model_id: Optional[str]) -> frozenset:
    """
    モデルが受け付けない、contentブロックの種類("image" / "document")を返す(UNSUPPORTED_BLOCK_RULESによる)

    例: gpt-oss は画像・文書、GPT本体・Grok・Kimi は文書、Ergo は画像・文書。Claude・Nova等は、すべて受け付ける。

    Return the content block types ("image" / "document") the model does not accept (by UNSUPPORTED_BLOCK_RULES).
    """
    provider, model_name = split_model_id(model_id)

    unsupported = set()
    for rule_provider, name_prefixes, block_types in UNSUPPORTED_BLOCK_RULES:
        if provider == rule_provider and (not name_prefixes or model_name.startswith(name_prefixes)):
            unsupported |= block_types

    return frozenset(unsupported)


# ---------------------------------------------------------------------------
# 正規形 -> Converse / Canonical -> Converse
# ---------------------------------------------------------------------------
def build_converse_params(request) -> dict:
    """
    CompletionRequest(正規形)から、bedrock-runtimeのconverseに渡すパラメータを作る

    cache_control(Prompt Caching)は、cachePointに対応しないモデル向けに、すべて取り除く。
    "_"始まりのキー、Anthropic固有のブロック(thinking等)も渡さない。
    モデルが受け付けない種類の添付(gpt-ossの画像・文書、GPT本体の文書)は、履歴(過去のターン)では注記に置き換える
    (今回のターンの添付はそのまま送る。ただし、テキストの文書は本文に展開する)。

    Build the parameters passed to bedrock-runtime's converse from a CompletionRequest (canonical form).
    cache_control (Prompt Caching) is removed entirely since the target models do not support cachePoint.
    Keys starting with "_" and Anthropic-specific blocks (thinking, etc.) are not passed either.
    Attachments of a type the model does not accept (images/documents for gpt-oss, documents for GPT) are replaced with a note
    in the history (past turns). Attachments in the current turn are sent as-is, except that text documents are expanded into the text.
    """
    params = {
        "modelId": request.model_id,
        "messages": convert_messages(
            request.messages, unsupported_block_types=get_unsupported_block_types(request.model_id)),
        "inferenceConfig": {"maxTokens": request.max_tokens},
    }

    system = convert_system(request.system)
    if system:
        params["system"] = system

    tool_config = convert_tools(request.tools)
    if tool_config:
        params["toolConfig"] = tool_config

    return params


def convert_system(system: Optional[list]) -> Optional[list]:
    """systemブロック配列を、Converseのsystem(textのみ)に変換する"""
    if not system:
        return None

    blocks = [
        {"text": block["text"]}
        for block in system
        if isinstance(block, dict) and block.get("type", "text") == "text" and block.get("text")
    ]
    return blocks or None


def convert_tools(tools: Optional[list]) -> Optional[dict]:
    """ツール定義(name / description / input_schema)を、Converseのtoolconfigに変換する(toolChoiceはautoを指定)"""
    if not tools:
        return None

    tool_specs = []
    for tool in tools:
        spec = {
            "name": tool["name"],
            "inputSchema": {"json": tool.get("input_schema") or {"type": "object", "properties": {}}},
        }
        if tool.get("description"):
            spec["description"] = tool["description"]
        tool_specs.append({"toolSpec": spec})

    return {"tools": tool_specs, "toolChoice": {"auto": {}}}


def convert_messages(messages: list, unsupported_block_types: frozenset = frozenset()) -> list:
    """
    会話ターン一覧(正規形)を、Converseのmessagesに変換する

    変換後にcontentが空になるターン(thinkingのみ等)は、取り除く。

    unsupported_block_typesに、モデルが受け付けないブロックの種類("image" / "document")を渡すと、
    最後のターン(今回の問い合わせ)を除く過去のターンのそのブロックを、読めない旨の注記に置き換える。
    別のモデル(Claude等)で添付を送った履歴を渡しても、以降のターンがエラーにならないようにするため。
    最後のターンの添付は、置き換えずにそのまま送る(モデルのエラーとして、添付が使えないことを利用者に伝える)。
    ただし、テキストの文書(source.type == "text")は、どのターンでも、注記ではなく本文のtextに展開して送る。

    Convert the list of conversation turns (canonical form) to Converse messages.
    Turns whose content becomes empty after conversion (e.g. thinking only) are dropped.

    If unsupported_block_types (block types the model does not accept: "image" / "document") is given,
    those blocks in past turns (all turns except the last one, i.e. the current request) are replaced with a note
    that they cannot be read. This keeps later turns from failing when a history in which attachments were sent
    to another model (Claude, etc.) is passed. Attachments in the last turn are sent as-is
    (the model's error tells the user that attachments cannot be used).
    Text documents (source.type == "text") are expanded into a text block instead of a note, in every turn.
    """
    converted = []
    last_index = len(messages) - 1
    for index, turn in enumerate(messages):
        content = turn.get("content")
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]

        is_history = index < last_index
        blocks = [
            b for b in (_convert_block(block, unsupported_block_types, is_history) for block in (content or [])) if b
        ]
        if blocks:
            converted.append({"role": turn["role"], "content": blocks})

    return converted


def _convert_block(block: dict, unsupported_block_types: frozenset = frozenset(), is_history: bool = False) -> Optional[dict]:
    """contentブロック1件を変換する。Converseに渡せない・渡す必要のないブロックはNone"""
    block_type = block.get("type")

    if block_type in unsupported_block_types:
        if block_type == "document" and (block.get("source") or {}).get("type") == "text":
            return _text_document_to_text(block)
        if is_history:
            return {"text": _omitted_attachment_note(block)}

    if block_type == "text":
        # 空文字のtextブロックはConverseが拒否するため取り除く
        # Converse rejects an empty text block, so drop it
        return {"text": block["text"]} if block.get("text") else None

    if block_type == "tool_use":
        return {"toolUse": {
            "toolUseId": block["id"],
            "name": _sanitize_tool_name(block.get("name")),
            "input": block.get("input") or {},
        }}

    if block_type == "tool_result":
        return _convert_tool_result(block, unsupported_block_types, is_history)

    if block_type == "image":
        return _convert_image(block)

    if block_type == "document":
        return _convert_document(block)

    # thinking / redacted_thinking など、他のサービスへ送れない(送る必要のない)ブロックは取り除く
    # Blocks that cannot (and need not) be sent to other services, such as thinking / redacted_thinking, are dropped
    return None


def _text_document_to_text(block: dict) -> Optional[dict]:
    """
    テキストの文書(source.type == "text")を、文書ブロックを受け付けないモデル向けに、textブロックに展開する(ファイル名があれば、属性にしたタグで囲む)

    Expand a text document into a text block for models that do not accept document blocks (wrapped in a tag with the file name, if any).
    """
    data = str((block.get("source") or {}).get("data") or "")
    if not data.strip():
        return None

    # 角括弧の注記("[Attached file: ...]")の形式では、gpt-ossが「添付は読めない」と答えたため(実機で確認)、タグで囲む
    # (gpt-oss-120bで、タグ・説明文・コードフェンスは3/3回で内容を読み取れたが、角括弧の注記は0/3回だった)
    # The bracketed note form made gpt-oss answer that it cannot read the attachment (confirmed on the real model), so wrap it in a tag
    title = str(block.get("title") or "").replace('"', "'")
    return {"text": f'<attached_file name="{title}">\n{data}\n</attached_file>' if title else data}


def _omitted_attachment_note(block: dict) -> str:
    """省略した添付(画像・文書)の代わりに入れる注記(ファイル名があれば含める)"""
    title = block.get("title")
    kind = _UNSUPPORTED_BLOCK_NOUNS.get(block.get("type"), "attachments")
    return _ATTACHMENT_OMITTED_NOTE.format(kind=kind, title=f' ("{title}")' if title else "")


def _sanitize_tool_name(name: Optional[str]) -> str:
    """
    履歴のtool_useの名前を、Converse APIの制約に合う名前にする

    モデルが、定義にないツール名(例: container.exec / functions.xxx のように、"."等を含むもの)を出すことがある。
    その名前は、ツールが無いというエラーの結果とともに履歴に残るが、そのまま次の問い合わせで送ると、Converse APIに
    ValidationExceptionで拒否され、以降の問い合わせがすべて失敗してしまう。そのため、使えない文字は"_"に置き換える。
    (ツールの実行は、モデルが出した名前そのままで行い済みのため、履歴の名前を変えても影響しない)

    Make the name of a tool_use in the history satisfy the Converse API constraint.

    A model sometimes emits a tool name that is not defined (e.g. one containing "." such as container.exec / functions.xxx).
    That name stays in the history together with the "no such tool" error result, and sending it as-is in the next request
    makes the Converse API reject it with a ValidationException, so every later request would fail.
    Characters that are not allowed are therefore replaced with "_".
    (The tool was already executed with the name the model emitted, so changing the name in the history has no side effect.)
    """
    raw_name = str(name or "")
    sanitized = _TOOL_NAME_INVALID_CHARS.sub("_", _strip_special_tokens(raw_name) or raw_name)[:_TOOL_NAME_MAX_LENGTH]
    return sanitized or _TOOL_NAME_FALLBACK


def _strip_special_tokens(name: str) -> str:
    """ツール名の、特殊トークン("<|"以降)と前後の空白を取り除く(例: list-accessible-menus<|channel|>json -> list-accessible-menus)"""
    return name.split(_SPECIAL_TOKEN_START, 1)[0].strip()


def repair_tool_name(name: str, known_tool_names: Optional[set]) -> str:
    """
    モデルが返したツール名が、定義済みのツール名でない場合に、定義済みの名前に直せるなら直す

    モデルの出力から特殊トークンが漏れて、本物のツール名の末尾に付くことがある
    (例: gpt-ossが list-accessible-menus<|channel|>json を返す)。そのまま実行するとツールが見つからず失敗するため、
    次の順に候補を作り、定義済みのツール名に一致するものがあれば、それを使う。
      1. 特殊トークン("<|"以降)と前後の空白を取り除く
      2. 名前空間の接頭辞(最後の"."より前。例: functions.get_menu_list)を取り除く
    定義済みの名前に一致しない場合は、推測で別のツールにせず、名前をそのまま返す。

    If the tool name returned by the model is not a defined tool name, fix it to a defined name when possible.

    Special tokens may leak from the model's output and get attached to the end of a real tool name
    (e.g. gpt-oss returns list-accessible-menus<|channel|>json). Executing it as-is fails because the tool is not found,
    so candidates are built in the following order, and the first one matching a defined tool name is used.
      1. Remove the special tokens (everything from "<|") and surrounding whitespace
      2. Remove a namespace prefix (everything up to the last "."; e.g. functions.get_menu_list)
    If nothing matches a defined name, the name is returned as-is (it is never guessed into a different tool).
    """
    if not known_tool_names or name in known_tool_names:
        return name

    stripped = _strip_special_tokens(name)
    candidates = [stripped]
    if "." in stripped:
        candidates.append(stripped.rsplit(".", 1)[-1])

    for candidate in candidates:
        if candidate in known_tool_names:
            return candidate

    return name


def _convert_tool_result(block: dict, unsupported_block_types: frozenset = frozenset(), is_history: bool = False) -> dict:
    content = block.get("content")
    if isinstance(content, str):
        inner = [{"text": content}] if content else []
    elif isinstance(content, list):
        inner = [b for b in (_convert_block(c, unsupported_block_types, is_history) for c in content) if b]
    else:
        inner = []

    # 結果が空の場合も、contentを空のリストにはできない(実機の6モデルで、すべてValidationExceptionになる)。
    # 空文字のtextは、tool_resultのcontent内では6モデルで受け付けられたが、モデルによっては拒否される可能性があるため、
    # 受け付けられることを確認済みの空白1文字にする(会話の本文のtextブロックでは、空文字は拒否される)
    # Even when the result is empty, content cannot be an empty list (all 6 models tested returned a ValidationException).
    # An empty text inside tool_result content was accepted by those 6 models, but some model may reject it,
    # so a single space (confirmed to be accepted) is used instead (an empty text is rejected as a message body block).
    if not inner:
        inner = [{"text": " "}]

    tool_result = {"toolUseId": block["tool_use_id"], "content": inner}
    if block.get("is_error"):
        tool_result["status"] = "error"

    return {"toolResult": tool_result}


def _convert_image(block: dict) -> Optional[dict]:
    source = block.get("source") or {}
    image_format = _IMAGE_FORMATS.get(source.get("media_type"))
    if source.get("type") != "base64" or not image_format or not source.get("data"):
        globals.logger.warning(f"Unsupported image block was dropped: media_type={source.get('media_type')}")
        return None

    return {"image": {"format": image_format, "source": {"bytes": base64.b64decode(source["data"])}}}


def _convert_document(block: dict) -> Optional[dict]:
    source = block.get("source") or {}
    source_type = source.get("type")

    if source_type == "base64":
        document_format = _DOCUMENT_FORMATS.get(source.get("media_type"))
        data = base64.b64decode(source["data"]) if source.get("data") else None
    elif source_type == "text":
        # 生テキストのドキュメント
        document_format = "txt"
        data = str(source.get("data") or "").encode("utf-8")
    else:
        document_format = None
        data = None

    if not document_format or not data:
        globals.logger.warning(f"Unsupported document block was dropped: source_type={source_type}, media_type={source.get('media_type')}")
        return None

    return {"document": {
        "format": document_format,
        "name": _document_name(block.get("title")),
        "source": {"bytes": data},
    }}


def _document_name(title: Optional[str]) -> str:
    """
    Converseのdocument.nameの制約(英数字・空白・ハイフン・丸括弧・角括弧のみ、連続する空白は不可)に合わせた名前にする

    Make a name that satisfies the constraints of Converse's document.name
    (only alphanumerics, whitespace, hyphens, parentheses and square brackets; no consecutive whitespace)
    """
    name = re.sub(r"[^A-Za-z0-9\-\(\)\[\] ]", " ", str(title or ""))
    name = re.sub(r" +", " ", name).strip()
    return name or "document"


# ---------------------------------------------------------------------------
# Converse -> 正規形 / Converse -> canonical
# ---------------------------------------------------------------------------
def parse_converse_response(response: dict, latency_ms: int, known_tool_names: Optional[set] = None) -> CompletionResult:
    """
    converseの応答を、CompletionResult(正規形)に変換する

    思考過程(reasoningContent)は、正規形のcontentには含めない(履歴・UIへ渡さない)。
    known_tool_namesに定義済みのツール名を渡すと、モデルが返したツール名を、定義済みの名前に直す(repair_tool_name)。

    Convert a converse response to a CompletionResult (canonical form).
    The reasoning (reasoningContent) is not included in the canonical content (it is not passed to the history or the UI).
    If the defined tool names are passed as known_tool_names, the tool name the model returned is fixed to a defined name (repair_tool_name).
    """
    message = (response.get("output") or {}).get("message") or {}

    content = []
    for block in message.get("content") or []:
        if "text" in block:
            content.append({"type": "text", "text": block["text"]})
        elif "toolUse" in block:
            tool_use = block["toolUse"]
            content.append({
                "type": "tool_use",
                "id": tool_use["toolUseId"],
                "name": repair_tool_name(tool_use["name"], known_tool_names),
                "input": tool_use.get("input") or {},
            })

    usage = response["usage"]
    return CompletionResult(
        content=content,
        stop_reason=response.get("stopReason"),
        usage=Usage(
            input_tokens=usage["inputTokens"],
            output_tokens=usage["outputTokens"],
            cache_creation_input_tokens=usage.get("cacheWriteInputTokens", 0),
            cache_read_input_tokens=usage.get("cacheReadInputTokens", 0),
        ),
        http_status=response.get("ResponseMetadata", {}).get("HTTPStatusCode"),
        latency_ms=latency_ms,
    )
