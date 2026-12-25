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
Bedrock Converse API 対応(services/ai_assistant/providers/bedrock_converse.py と、bedrock_invoke.pyの振り分け)の単体テスト

変換処理はAWSへ接続しない関数なので、そのままテストする。プロバイダーのテストは、bedrock-runtimeクライアントをモックする。
globals.loggerの初期化のためだけに、各テストの引数にconnexion_clientを含める(HTTPリクエストは行わない)。
"""

import base64
import json
from unittest import mock

import pytest
from botocore.exceptions import ClientError, ConnectTimeoutError, ReadTimeoutError

from services.ai_assistant.providers import bedrock_converse
from services.ai_assistant.providers.base import (
    AiProviderError,
    CompletionRequest,
    KIND_MAX_TOKENS_EXCEEDED,
    KIND_TIMEOUT,
    KIND_UPSTREAM,
)
from services.ai_assistant.providers import bedrock_invoke
from services.ai_assistant.providers.bedrock_invoke import BedrockCacheProvider, BedrockManualProvider


# ==================== モデルの判定 ====================

@pytest.mark.parametrize("model_id, provider", [
    ("openai.gpt-oss-20b-1:0", "openai"),
    ("openai.gpt-oss-120b-1:0", "openai"),
    ("anthropic.claude-3-5-sonnet-20240620-v1:0", "anthropic"),
    ("global.anthropic.claude-opus-5", "anthropic"),
    ("apac.anthropic.claude-sonnet-4-20250514-v1:0", "anthropic"),
    # モデル名にドットを含むGPT本体(推論プロファイル・基礎モデル)
    ("global.openai.gpt-5.4", "openai"),
    ("global.openai.gpt-6.3-astra", "openai"),
    ("openai.gpt-6.1-sol", "openai"),
    ("no-dot-model", ""),
    ("", ""),
    (None, ""),
])
def test_get_model_provider(connexion_client, model_id, provider):
    """モデルIDからプロバイダー名を取り出す(UIのgetModelFamilyと同じ規則)"""
    assert bedrock_converse.get_model_provider(model_id) == provider


@pytest.mark.parametrize("model_id, model_name", [
    ("global.openai.gpt-5.4", ("openai", "gpt-5.4")),
    ("global.openai.gpt-6.3-astra", ("openai", "gpt-6.3-astra")),
    ("openai.gpt-oss-20b-1:0", ("openai", "gpt-oss-20b-1:0")),
    ("apac.anthropic.claude-sonnet-4-20250514-v1:0", ("anthropic", "claude-sonnet-4-20250514-v1:0")),
    # 既知のプロバイダー名が無い場合は、最後のドットで分ける
    ("unknown.some-model", ("unknown", "some-model")),
    ("", ("", "")),
    (None, ("", "")),
])
def test_split_model_id(connexion_client, model_id, model_name):
    """モデルIDを(プロバイダー名, モデル名)に分ける。モデル名にドットを含むモデルも正しく分ける"""
    assert bedrock_converse.split_model_id(model_id) == model_name


@pytest.mark.parametrize("model_id, expected", [
    ("openai.gpt-oss-20b-1:0", True),
    ("openai.gpt-oss-120b-1:0", True),
    ("global.openai.gpt-5.4", True),
    ("global.openai.gpt-6.3-astra", True),
    ("anthropic.claude-3-5-sonnet-20240620-v1:0", False),
    ("global.anthropic.claude-opus-5", False),
    ("jp.anthropic.claude-sonnet-5-5", False),
    # Claude以外は、すべてConverse API
    ("amazon.nova-pro-v1:0", True),
    ("apac.amazon.nova-lite-v1:0", True),
    ("global.xai.grok-4.6", True),
    ("global.moonshotai.kimi-k3.1", True),
    ("global.zai.glm-5.3", True),
    # プロバイダー名が取り出せない場合は、従来どおりInvokeModel
    ("no-dot-model", False),
    ("", False),
    (None, False),
])
def test_is_converse_model(connexion_client, model_id, expected):
    """Claude(anthropic)は従来どおりInvokeModel、それ以外はConverse APIで呼び出す"""
    assert bedrock_converse.is_converse_model(model_id) is expected


def _summary(**update):
    return dict({
        "modelId": "openai.gpt-oss-20b-1:0",
        "modelName": "gpt-oss-20b",
        "modelArn": "arn:aws:bedrock:ap-northeast-1::foundation-model/openai.gpt-oss-20b-1:0",
        "inputModalities": ["TEXT"],
        "outputModalities": ["TEXT"],
        "inferenceTypesSupported": ["ON_DEMAND"],
        "modelLifecycle": {"status": "ACTIVE"},
    }, **update)


def test_is_on_demand_foundation_model(connexion_client):
    """基礎モデルのIDで直接呼べる(ON_DEMAND)ACTIVEなモデルは、プロバイダー・入出力を問わず一覧に出す"""
    assert bedrock_invoke._is_on_demand_foundation_model(_summary()) is True
    assert bedrock_invoke._is_on_demand_foundation_model(_summary(modelId="openai.gpt-oss-safeguard-20b")) is True
    assert bedrock_invoke._is_on_demand_foundation_model(_summary(modelId="qwen.qwen3-32b-v1:0")) is True
    assert bedrock_invoke._is_on_demand_foundation_model(_summary(outputModalities=["EMBEDDING"])) is True
    assert bedrock_invoke._is_on_demand_foundation_model(_summary(inferenceTypesSupported=["INFERENCE_PROFILE", "ON_DEMAND"])) is True


@pytest.mark.parametrize("update", [
    {"modelId": None},
    {"modelId": ""},
    {"inferenceTypesSupported": ["INFERENCE_PROFILE"]},
    {"inferenceTypesSupported": []},
    {"inferenceTypesSupported": None},
    {"modelLifecycle": {"status": "LEGACY"}},
])
def test_is_not_on_demand_foundation_model(connexion_client, update):
    """基礎モデルのIDで呼べない(ON_DEMANDでない)・ACTIVEでないモデルは、基礎モデルとしては出さない"""
    assert bedrock_invoke._is_on_demand_foundation_model(_summary(**update)) is False


def test_is_on_demand_foundation_model_missing_lifecycle(connexion_client):
    """ライフサイクルの情報が無い場合は、ACTIVEとみなす(ON_DEMANDの条件のみで判定)"""
    assert bedrock_invoke._is_on_demand_foundation_model(
        {"modelId": "openai.gpt-oss-20b-1:0", "inferenceTypesSupported": ["ON_DEMAND"]}) is True


# ==================== 正規形 -> Converse ====================

def test_convert_messages_text(connexion_client):
    messages = [
        {"role": "user", "content": [{"type": "text", "text": "こんにちは"}], "_timestamp": "2026-01-01T00:00:00.000Z"},
        {"role": "assistant", "content": [{"type": "text", "text": "どうも"}], "_thinkingMs": 10, "_model": "m"},
    ]
    assert bedrock_converse.convert_messages(messages) == [
        {"role": "user", "content": [{"text": "こんにちは"}]},
        {"role": "assistant", "content": [{"text": "どうも"}]},
    ]


def test_convert_messages_string_content(connexion_client):
    """contentが文字列のターンも変換できる"""
    assert bedrock_converse.convert_messages([{"role": "user", "content": "こんにちは"}]) == [
        {"role": "user", "content": [{"text": "こんにちは"}]},
    ]


def test_convert_messages_blank_text_is_dropped(connexion_client):
    """空文字のtextブロックはConverseが拒否するため取り除く。取り除いてcontentが空になるターンも取り除く"""
    messages = [
        {"role": "user", "content": [{"type": "text", "text": ""}, {"type": "text", "text": "質問"}]},
        {"role": "assistant", "content": [{"type": "text", "text": ""}]},
        {"role": "user", "content": []},
    ]
    assert bedrock_converse.convert_messages(messages) == [
        {"role": "user", "content": [{"text": "質問"}]},
    ]


def test_convert_messages_tool_use_and_parallel_tool_results(connexion_client):
    """tool_useはtoolUseに、並列のtool_resultは1つのユーザーターンの複数のtoolResultになる"""
    messages = [
        {"role": "user", "content": [{"type": "text", "text": "東京と大阪の天気は？"}]},
        {"role": "assistant", "content": [
            {"type": "text", "text": "調べます。"},
            {"type": "tool_use", "id": "t1", "name": "get_weather", "input": {"city": "東京"}},
            {"type": "tool_use", "id": "t2", "name": "get_weather", "input": {"city": "大阪"}},
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "晴れ"},
            {"type": "tool_result", "tool_use_id": "t2", "content": "雨", "is_error": True},
        ]},
    ]
    assert bedrock_converse.convert_messages(messages) == [
        {"role": "user", "content": [{"text": "東京と大阪の天気は？"}]},
        {"role": "assistant", "content": [
            {"text": "調べます。"},
            {"toolUse": {"toolUseId": "t1", "name": "get_weather", "input": {"city": "東京"}}},
            {"toolUse": {"toolUseId": "t2", "name": "get_weather", "input": {"city": "大阪"}}},
        ]},
        {"role": "user", "content": [
            {"toolResult": {"toolUseId": "t1", "content": [{"text": "晴れ"}]}},
            {"toolResult": {"toolUseId": "t2", "content": [{"text": "雨"}], "status": "error"}},
        ]},
    ]


@pytest.mark.parametrize("name, expected", [
    ("get_weather", "get_weather"),
    ("search-docs_2", "search-docs_2"),
    ("container.exec", "container_exec"),
    ("functions.get_menu_list", "functions_get_menu_list"),
    ("repo_browser.print_tree", "repo_browser_print_tree"),
    ("list-accessible-menus<|channel|>json", "list-accessible-menus"),
    ("get_menu_list <|constrain|>json", "get_menu_list"),
    ("<|channel|>json", "__channel__json"),
    ("ns:tool/name", "ns_tool_name"),
    ("ツール", "___"),
    ("", "unknown_tool"),
    (None, "unknown_tool"),
    ("a" * 70, "a" * 64),
])
def test_convert_messages_sanitizes_tool_use_name(connexion_client, name, expected):
    """履歴のtool_useの名前は、Converse APIの制約([a-zA-Z0-9_-]+、1〜64文字)に合わせる。
    モデルが出した定義にないツール名("."を含むもの等)が履歴に残っても、以降の問い合わせが拒否されないようにするため
    """
    messages = [
        {"role": "user", "content": [{"type": "text", "text": "実行して"}]},
        {"role": "assistant", "content": [
            {"type": "text", "text": "実行します"},
            {"type": "tool_use", "id": "t1", "name": name, "input": {"cmd": "ls"}},
        ]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "unknown tool", "is_error": True}]},
    ]
    converted = bedrock_converse.convert_messages(messages)

    tool_use = converted[1]["content"][1]["toolUse"]
    assert tool_use["name"] == expected
    assert tool_use["toolUseId"] == "t1", "the id that pairs with the tool result is unchanged"
    assert tool_use["input"] == {"cmd": "ls"}
    assert converted[2]["content"][0]["toolResult"]["toolUseId"] == "t1"


def test_convert_messages_tool_result_blocks_and_empty(connexion_client):
    """tool_resultのcontentがブロック配列でも変換でき、空の場合は空白1文字のtextで返す(空のリスト・空文字にはしない)"""
    messages = [{"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": "結果"}]},
        {"type": "tool_result", "tool_use_id": "t2", "content": ""},
        {"type": "tool_result", "tool_use_id": "t3"},
        {"type": "tool_result", "tool_use_id": "t4", "content": []},
        {"type": "tool_result", "tool_use_id": "t5", "content": [{"type": "text", "text": ""}]},
    ]}]
    assert bedrock_converse.convert_messages(messages) == [{"role": "user", "content": [
        {"toolResult": {"toolUseId": "t1", "content": [{"text": "結果"}]}},
        {"toolResult": {"toolUseId": "t2", "content": [{"text": " "}]}},
        {"toolResult": {"toolUseId": "t3", "content": [{"text": " "}]}},
        {"toolResult": {"toolUseId": "t4", "content": [{"text": " "}]}},
        {"toolResult": {"toolUseId": "t5", "content": [{"text": " "}]}},
    ]}]


def test_convert_messages_removes_cache_control_thinking_and_underscore_keys(connexion_client):
    """cache_control(Prompt Caching)・thinking・"_"始まりのキーは、Converseへ渡さない"""
    messages = [
        {"role": "user", "content": [
            {"type": "text", "text": "質問", "cache_control": {"type": "ephemeral"}, "_provider_meta": {"x": 1}},
        ]},
        {"role": "assistant", "content": [
            {"type": "thinking", "thinking": "考え中", "signature": "sig"},
            {"type": "redacted_thinking", "data": "xxx"},
            {"type": "text", "text": "回答", "cache_control": {"type": "ephemeral"}},
        ]},
        {"role": "assistant", "content": [{"type": "thinking", "thinking": "これだけのターン", "signature": "sig"}]},
    ]
    converted = bedrock_converse.convert_messages(messages)
    assert converted == [
        {"role": "user", "content": [{"text": "質問"}]},
        {"role": "assistant", "content": [{"text": "回答"}]},
    ]
    serialized = json.dumps(converted)
    assert "cache_control" not in serialized
    assert "cachePoint" not in serialized
    assert "_provider_meta" not in serialized


def test_convert_messages_image(connexion_client):
    """画像(base64)はConverseのimageブロック(バイト列)に変換する"""
    data = base64.b64encode(b"\x89PNG-dummy").decode()
    messages = [{"role": "user", "content": [
        {"type": "text", "text": "これは何色？"},
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}},
    ]}]
    assert bedrock_converse.convert_messages(messages) == [{"role": "user", "content": [
        {"text": "これは何色？"},
        {"image": {"format": "png", "source": {"bytes": b"\x89PNG-dummy"}}},
    ]}]


def test_convert_messages_unsupported_image_is_dropped(connexion_client):
    """変換できない画像(未対応の形式・URL指定・データなし)は取り除く"""
    messages = [{"role": "user", "content": [
        {"type": "text", "text": "質問"},
        {"type": "image", "source": {"type": "base64", "media_type": "image/tiff", "data": "AAAA"}},
        {"type": "image", "source": {"type": "url", "url": "https://example.com/a.png"}},
        {"type": "image", "source": {"type": "base64", "media_type": "image/png"}},
    ]}]
    assert bedrock_converse.convert_messages(messages) == [{"role": "user", "content": [{"text": "質問"}]}]


def test_convert_messages_document_pdf_and_text(connexion_client):
    """PDF(base64)と生テキストのドキュメントを、Converseのdocumentブロックに変換する"""
    pdf = base64.b64encode(b"%PDF-dummy").decode()
    messages = [{"role": "user", "content": [
        {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": pdf}, "title": "報告書 (v1).pdf"},
        {"type": "document", "source": {"type": "text", "media_type": "text/plain", "data": "メモの内容"}, "title": "memo.txt"},
    ]}]
    assert bedrock_converse.convert_messages(messages) == [{"role": "user", "content": [
        {"document": {"format": "pdf", "name": "(v1) pdf", "source": {"bytes": b"%PDF-dummy"}}},
        {"document": {"format": "txt", "name": "memo txt", "source": {"bytes": "メモの内容".encode("utf-8")}}},
    ]}]


@pytest.mark.parametrize("title, expected", [
    ("memo.txt", "memo txt"),
    ("a   b", "a b"),
    ("日本語のみ", "document"),
    ("", "document"),
    (None, "document"),
    ("report (final) [v2]", "report (final) [v2]"),
])
def test_document_name_is_sanitized(connexion_client, title, expected):
    """document.nameは、英数字・空白・ハイフン・丸括弧・角括弧のみ、連続する空白なしにする"""
    assert bedrock_converse._document_name(title) == expected


_NOTE = "[Attachment omitted: this model cannot read images.]"
_DOC_NOTE = '[Attachment omitted: this model cannot read documents. ("report.pdf")]'


def _attachment_history():
    """過去のターンに画像とPDF、最後のターンに画像がある履歴(Claudeで添付を送ったあとに、gpt-ossへ切り替えた想定)"""
    png = base64.b64encode(b"\x89PNG-dummy").decode()
    pdf = base64.b64encode(b"%PDF-dummy").decode()
    return [
        {"role": "user", "content": [
            {"type": "text", "text": "この資料を見て"},
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": png}},
            {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": pdf}, "title": "report.pdf"},
        ]},
        {"role": "assistant", "content": [{"type": "text", "text": "見ました"}]},
        {"role": "user", "content": [
            {"type": "text", "text": "この画像は？"},
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": png}},
        ]},
    ]


@pytest.mark.parametrize("model_id, expected", [
    # gpt-oss: 画像も文書も受け付けない
    ("openai.gpt-oss-20b-1:0", {"image", "document"}),
    ("openai.gpt-oss-120b-1:0", {"image", "document"}),
    # GPT本体: 画像は受け付ける(実機で確認)が、文書は受け付けない
    ("global.openai.gpt-5.4", {"document"}),
    ("global.openai.gpt-6.3-astra", {"document"}),
    # Grok・Kimi: 文書のみ受け付けない / Ergo: 画像・文書とも受け付けない(実機で確認)
    ("global.xai.grok-4.6", {"document"}),
    ("global.moonshotai.kimi-k3", {"document"}),
    ("global.amazon.ergo-1.0", {"image", "document"}),
    # Nova・Claude等: すべて受け付ける(ルールに無いモデルも同じ)
    ("apac.amazon.nova-pro-v1:0", set()),
    ("global.amazon.nova-2-lite-v1:0", set()),
    ("global.anthropic.claude-opus-5", set()),
    ("global.zai.glm-5.3", set()),
    (None, set()),
])
def test_get_unsupported_block_types(connexion_client, model_id, expected):
    """モデルが受け付けないブロックの種類を、モデルごとに返す"""
    assert bedrock_converse.get_unsupported_block_types(model_id) == frozenset(expected)


_BOTH = frozenset({"image", "document"})


def test_convert_messages_omits_history_attachments_but_keeps_last_turn(connexion_client):
    """過去のターンの画像・文書は注記に置き換え、最後のターン(今回の問い合わせ)の添付はそのまま送る"""
    converted = bedrock_converse.convert_messages(_attachment_history(), unsupported_block_types=_BOTH)

    assert converted[0] == {"role": "user", "content": [
        {"text": "この資料を見て"},
        {"text": _NOTE},
        {"text": _DOC_NOTE},
    ]}
    assert converted[1] == {"role": "assistant", "content": [{"text": "見ました"}]}
    assert converted[2] == {"role": "user", "content": [
        {"text": "この画像は？"},
        {"image": {"format": "png", "source": {"bytes": b"\x89PNG-dummy"}}},
    ]}, "the attachment in the last turn is sent as-is (the model reports the error)"


def test_convert_messages_keeps_history_attachments_by_default(connexion_client):
    """unsupported_block_typesを指定しない場合は、過去のターンの添付も変換して送る(画像・文書に対応したモデル向け)"""
    converted = bedrock_converse.convert_messages(_attachment_history())
    assert converted[0]["content"][1] == {"image": {"format": "png", "source": {"bytes": b"\x89PNG-dummy"}}}
    assert converted[0]["content"][2]["document"]["format"] == "pdf"


def test_convert_messages_omits_attachments_inside_history_tool_result(connexion_client):
    """過去のターンのtool_resultに含まれる画像も、注記に置き換える"""
    png = base64.b64encode(b"\x89PNG-dummy").decode()
    messages = [
        {"role": "user", "content": [{"type": "text", "text": "スクリーンショットを撮って"}]},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "screenshot", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": [
            {"type": "text", "text": "撮影しました"},
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": png}},
        ]}]},
        {"role": "assistant", "content": [{"type": "text", "text": "撮影できました"}]},
        {"role": "user", "content": [{"type": "text", "text": "ありがとう"}]},
    ]
    converted = bedrock_converse.convert_messages(messages, unsupported_block_types=_BOTH)
    assert converted[2] == {"role": "user", "content": [{"toolResult": {"toolUseId": "t1", "content": [
        {"text": "撮影しました"}, {"text": _NOTE}]}}]}


def test_convert_messages_omits_only_unsupported_block_types(connexion_client):
    """GPT本体のように文書だけ受け付けないモデルでは、履歴の画像はそのまま送り、文書だけ注記に置き換える"""
    converted = bedrock_converse.convert_messages(_attachment_history(), unsupported_block_types=frozenset({"document"}))
    assert converted[0]["content"] == [
        {"text": "この資料を見て"},
        {"image": {"format": "png", "source": {"bytes": b"\x89PNG-dummy"}}},
        {"text": _DOC_NOTE},
    ]


def test_convert_messages_expands_text_document_for_unsupported_model(connexion_client):
    """文書を受け付けないモデルへは、テキストの文書を、今回のターンも含めて本文のtextに展開する(PDF等は展開できない)"""
    messages = [
        {"role": "user", "content": [
            {"type": "text", "text": "メモです"},
            {"type": "document", "source": {"type": "text", "media_type": "text/plain", "data": "履歴のメモ"}, "title": "old.txt"},
        ]},
        {"role": "assistant", "content": [{"type": "text", "text": "はい"}]},
        {"role": "user", "content": [
            {"type": "text", "text": "これは？"},
            {"type": "document", "source": {"type": "text", "media_type": "text/plain", "data": "今回のメモ"}, "title": "new.txt"},
            {"type": "document", "source": {"type": "text", "media_type": "text/plain", "data": "名前なし"}},
            {"type": "document", "source": {"type": "text", "media_type": "text/plain", "data": "  "}, "title": "blank.txt"},
        ]},
    ]
    converted = bedrock_converse.convert_messages(messages, unsupported_block_types=frozenset({"document"}))
    assert converted[0]["content"][1] == {"text": '<attached_file name="old.txt">\n履歴のメモ\n</attached_file>'}
    assert converted[2]["content"] == [
        {"text": "これは？"},
        {"text": '<attached_file name="new.txt">\n今回のメモ\n</attached_file>'},
        {"text": "名前なし"},
    ], "blank text documents are dropped"
    assert '"document"' not in json.dumps(converted)


def test_convert_messages_sends_current_pdf_as_is_for_unsupported_model(connexion_client):
    """文書を受け付けないモデルでも、今回のターンのPDFは、置き換えずにそのまま送る(モデルのエラーで利用者に伝える)"""
    pdf = base64.b64encode(b"%PDF-dummy").decode()
    messages = [{"role": "user", "content": [
        {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": pdf}, "title": "a.pdf"}]}]
    converted = bedrock_converse.convert_messages(messages, unsupported_block_types=frozenset({"document"}))
    assert converted[0]["content"][0]["document"]["format"] == "pdf"


def test_convert_messages_omit_history_attachments_single_turn(connexion_client):
    """ターンが1つだけの場合は、そのターンが「最後のターン」なので、添付は置き換えない"""
    messages = _attachment_history()[2:]
    converted = bedrock_converse.convert_messages(messages, unsupported_block_types=_BOTH)
    assert "image" in converted[0]["content"][1]


def test_build_converse_params_keeps_history_images_for_gpt(connexion_client):
    """GPT本体への問い合わせでは、履歴の画像はそのまま送り、文書だけ注記に置き換える"""
    request = CompletionRequest(model_id="global.openai.gpt-6.3-astra", max_tokens=100, messages=_attachment_history())
    params = bedrock_converse.build_converse_params(request)

    assert params["modelId"] == "global.openai.gpt-6.3-astra"
    assert "image" in params["messages"][0]["content"][1]
    assert params["messages"][0]["content"][2] == {"text": _DOC_NOTE}
    assert "image" in params["messages"][2]["content"][1]


def test_build_converse_params_omits_history_attachments_for_text_only_model(connexion_client):
    """gpt-ossへの問い合わせでは、履歴の添付が注記に置き換わる。最後のターンの添付はそのまま"""
    request = CompletionRequest(model_id="openai.gpt-oss-20b-1:0", max_tokens=100, messages=_attachment_history())
    params = bedrock_converse.build_converse_params(request)

    assert params["messages"][0]["content"][1] == {"text": _NOTE}
    assert "image" in params["messages"][2]["content"][1]
    assert sum(1 for m in params["messages"] for b in m["content"] if "image" in b or "document" in b) == 1


def test_convert_system(connexion_client):
    """systemブロックは、cache_controlを外したtextのみにする"""
    system = [{"type": "text", "text": "あなたはアシスタントです", "cache_control": {"type": "ephemeral"}}]
    assert bedrock_converse.convert_system(system) == [{"text": "あなたはアシスタントです"}]
    assert bedrock_converse.convert_system(None) is None
    assert bedrock_converse.convert_system([]) is None
    assert bedrock_converse.convert_system([{"type": "text", "text": ""}]) is None


def test_convert_tools(connexion_client):
    """ツール定義をConverseのtoolConfigに変換する(toolChoiceはauto)。cache_controlは渡さない"""
    tools = [
        {"name": "get_weather", "description": "天気を返す",
         "input_schema": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}},
        {"name": "no_desc", "input_schema": None, "cache_control": {"type": "ephemeral"}},
    ]
    assert bedrock_converse.convert_tools(tools) == {
        "tools": [
            {"toolSpec": {
                "name": "get_weather",
                "description": "天気を返す",
                "inputSchema": {"json": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}},
            }},
            {"toolSpec": {"name": "no_desc", "inputSchema": {"json": {"type": "object", "properties": {}}}}},
        ],
        "toolChoice": {"auto": {}},
    }
    assert bedrock_converse.convert_tools(None) is None
    assert bedrock_converse.convert_tools([]) is None


def test_build_converse_params_minimal(connexion_client):
    """systemとtoolsが無い場合は、キー自体を渡さない"""
    request = CompletionRequest(
        model_id="openai.gpt-oss-20b-1:0", max_tokens=1000,
        messages=[{"role": "user", "content": [{"type": "text", "text": "こんにちは"}]}])
    assert bedrock_converse.build_converse_params(request) == {
        "modelId": "openai.gpt-oss-20b-1:0",
        "messages": [{"role": "user", "content": [{"text": "こんにちは"}]}],
        "inferenceConfig": {"maxTokens": 1000},
    }


def test_build_converse_params_full(connexion_client):
    request = CompletionRequest(
        model_id="openai.gpt-oss-120b-1:0", max_tokens=20480,
        messages=[{"role": "user", "content": [{"type": "text", "text": "こんにちは"}]}],
        system=[{"type": "text", "text": "SYS", "cache_control": {"type": "ephemeral"}}],
        tools=[{"name": "t", "description": "d", "input_schema": {"type": "object"}}])
    params = bedrock_converse.build_converse_params(request)
    assert params["system"] == [{"text": "SYS"}]
    assert params["toolConfig"]["toolChoice"] == {"auto": {}}
    assert params["inferenceConfig"] == {"maxTokens": 20480}
    assert "cache_control" not in json.dumps(params)


# ==================== Converse -> 正規形 ====================

def _converse_response(content, stop_reason="end_turn", usage=None, status=200):
    return {
        "output": {"message": {"role": "assistant", "content": content}},
        "stopReason": stop_reason,
        "usage": usage or {"inputTokens": 10, "outputTokens": 5, "totalTokens": 15},
        "ResponseMetadata": {"HTTPStatusCode": status},
    }


def test_parse_converse_response_drops_reasoning(connexion_client):
    """思考過程(reasoningContent)は、正規形のcontentに含めない"""
    result = bedrock_converse.parse_converse_response(_converse_response([
        {"reasoningContent": {"reasoningText": {"text": "thinking..."}}},
        {"text": "こんにちは"},
    ]), latency_ms=123)

    assert result.content == [{"type": "text", "text": "こんにちは"}]
    assert result.stop_reason == "end_turn"
    assert result.usage.input_tokens == 10
    assert result.usage.output_tokens == 5
    assert result.usage.total_tokens == 15
    assert result.usage.cache_creation_input_tokens == 0
    assert result.usage.cache_read_input_tokens == 0
    assert result.http_status == 200
    assert result.latency_ms == 123


def test_parse_converse_response_tool_use(connexion_client):
    """toolUseはtool_useブロックに変換し、stop_reasonはtool_useのまま返す"""
    result = bedrock_converse.parse_converse_response(_converse_response([
        {"reasoningContent": {"reasoningText": {"text": "call tool"}}},
        {"text": "調べます。"},
        {"toolUse": {"toolUseId": "tooluse_A", "name": "get_weather", "input": {"city": "東京"}}},
        {"toolUse": {"toolUseId": "tooluse_B", "name": "get_weather", "input": {"city": "大阪"}}},
    ], stop_reason="tool_use"), latency_ms=1)

    assert result.stop_reason == "tool_use"
    assert result.content == [
        {"type": "text", "text": "調べます。"},
        {"type": "tool_use", "id": "tooluse_A", "name": "get_weather", "input": {"city": "東京"}},
        {"type": "tool_use", "id": "tooluse_B", "name": "get_weather", "input": {"city": "大阪"}},
    ]


def test_parse_converse_response_cache_usage_and_only_reasoning(connexion_client):
    """キャッシュ関連のusageを持つ応答はそのまま引き継ぐ。思考のみで本文が無い場合は、contentが空になる"""
    result = bedrock_converse.parse_converse_response(_converse_response(
        [{"reasoningContent": {"reasoningText": {"text": "only thinking"}}}],
        stop_reason="max_tokens",
        usage={"inputTokens": 1, "outputTokens": 2, "totalTokens": 3, "cacheReadInputTokens": 7, "cacheWriteInputTokens": 9},
    ), latency_ms=1)

    assert result.content == []
    assert result.stop_reason == "max_tokens"
    assert result.usage.cache_read_input_tokens == 7
    assert result.usage.cache_creation_input_tokens == 9


# ==================== プロバイダーの振り分け(bedrock-runtimeクライアントをモック) ====================

def _provider_with_client(provider_class=BedrockManualProvider):
    provider = provider_class({})
    client = mock.Mock()
    provider._runtime_client = client
    return provider, client


def _request(model_id, **update):
    return CompletionRequest(**dict({
        "model_id": model_id,
        "max_tokens": 100,
        "messages": [{"role": "user", "content": [{"type": "text", "text": "こんにちは"}]}],
    }, **update))


def test_complete_converse_model_uses_converse(connexion_client):
    """OpenAI系のモデルは、converseで呼び出し(invoke_modelは呼ばない)、正規形で返す"""
    provider, client = _provider_with_client()
    client.converse.return_value = _converse_response([
        {"reasoningContent": {"reasoningText": {"text": "x"}}}, {"text": "こんにちは"}])

    result = provider.complete(_request("openai.gpt-oss-20b-1:0"))

    client.invoke_model.assert_not_called()
    client.converse.assert_called_once()
    assert client.converse.call_args.kwargs["modelId"] == "openai.gpt-oss-20b-1:0"
    assert client.converse.call_args.kwargs["inferenceConfig"] == {"maxTokens": 100}
    assert result.content == [{"type": "text", "text": "こんにちは"}]
    assert result.http_status == 200


def test_complete_claude_model_uses_invoke_model(connexion_client):
    """Claudeは従来どおりinvoke_modelで呼び出す(converseは呼ばない)"""
    provider, client = _provider_with_client()
    body = json.dumps({
        "content": [{"type": "text", "text": "Hello"}], "stop_reason": "end_turn",
        "usage": {"input_tokens": 3, "output_tokens": 4},
    }).encode()
    client.invoke_model.return_value = {
        "ResponseMetadata": {"HTTPStatusCode": 200}, "body": mock.Mock(read=mock.Mock(return_value=body))}

    result = provider.complete(_request("anthropic.claude-3-5-sonnet-20240620-v1:0"))

    client.converse.assert_not_called()
    client.invoke_model.assert_called_once()
    assert json.loads(client.invoke_model.call_args.kwargs["body"])["anthropic_version"] == "bedrock-2023-05-31"
    assert result.content == [{"type": "text", "text": "Hello"}]
    assert result.usage.total_tokens == 7


def test_complete_converse_reuses_client_across_retries(connexion_client):
    """クライアントは最初の呼び出しで1回だけ生成し、再試行でも使い回す"""
    provider = BedrockManualProvider({"accessKeyId": "a", "secretAccessKey": "b", "region": "ap-northeast-1"})
    client = mock.Mock()
    client.converse.return_value = _converse_response([{"text": "ok"}])
    session = mock.Mock()
    session.client.return_value = client

    with mock.patch("boto3.Session", return_value=session) as session_cls:
        provider.complete(_request("openai.gpt-oss-20b-1:0"))
        provider.complete(_request("openai.gpt-oss-20b-1:0"))

    session_cls.assert_called_once()
    assert session.client.call_args.args[0] == "bedrock-runtime"
    assert client.converse.call_count == 2


def _client_error(code, message, status):
    return ClientError(
        {"Error": {"Code": code, "Message": message}, "ResponseMetadata": {"HTTPStatusCode": status}}, "Converse")


def test_complete_converse_max_tokens_exceeded(connexion_client):
    """max_tokensがモデルの上限を超えたValidationExceptionは、上限値を持つmax_tokens_exceededになる(InvokeModelと同じ)"""
    provider, client = _provider_with_client()
    client.converse.side_effect = _client_error(
        "ValidationException",
        "The maximum tokens you requested exceeds the model limit of 128000. Try again with a maximum tokens value that is lower than 128000.",
        400)

    with pytest.raises(AiProviderError) as excinfo:
        provider.complete(_request("openai.gpt-oss-20b-1:0"))

    error = excinfo.value
    assert error.kind == KIND_MAX_TOKENS_EXCEEDED
    assert error.max_tokens_limit == 128000
    assert error.http_status == 400
    assert error.code == "ValidationException"


@pytest.mark.parametrize("code, message, status", [
    ("ValidationException", "This model doesn't support the image content block that you provided. Update the content block and try again.", 400),
    ("ValidationException", "Input length (180071) exceeds model's maximum context length (131072).", 400),
    ("AccessDeniedException", "You invoked an unsupported model or your request did not allow prompt caching.", 403),
    ("ThrottlingException", "Too many requests", 429),
])
def test_complete_converse_upstream_errors(connexion_client, code, message, status):
    """上限値を取り出せないエラーは、上流のステータス・コード・メッセージをそのまま持つupstreamになる"""
    provider, client = _provider_with_client()
    client.converse.side_effect = _client_error(code, message, status)

    with pytest.raises(AiProviderError) as excinfo:
        provider.complete(_request("openai.gpt-oss-20b-1:0"))

    error = excinfo.value
    assert error.kind == KIND_UPSTREAM
    assert error.max_tokens_limit is None
    assert error.http_status == status
    assert error.code == code
    assert error.message == message


def test_complete_converse_timeout_and_connection_errors(connexion_client):
    """タイムアウトはtimeout、それ以外の接続エラーはconnection(HTTPステータスなし)"""
    provider, client = _provider_with_client()

    client.converse.side_effect = ReadTimeoutError(endpoint_url="https://bedrock-runtime.ap-northeast-1.amazonaws.com")
    with pytest.raises(AiProviderError) as excinfo:
        provider.complete(_request("openai.gpt-oss-20b-1:0"))
    assert excinfo.value.kind == KIND_TIMEOUT
    assert excinfo.value.http_status is None

    client.converse.side_effect = ConnectTimeoutError(endpoint_url="https://bedrock-runtime.ap-northeast-1.amazonaws.com")
    with pytest.raises(AiProviderError) as excinfo:
        provider.complete(_request("openai.gpt-oss-20b-1:0"))
    assert excinfo.value.kind == KIND_TIMEOUT


# ==================== モデル一覧(Claudeの推論プロファイル + Converse APIのモデル) ====================

def _control_client(foundation_models, profiles):
    client = mock.Mock()
    client.list_foundation_models.return_value = {"modelSummaries": foundation_models}
    client.list_inference_profiles.return_value = {"inferenceProfileSummaries": profiles}
    return client


_CLAUDE_PROFILE = {
    "inferenceProfileId": "global.anthropic.claude-sonnet-5",
    "inferenceProfileName": "Claude Sonnet 5",
    "status": "ACTIVE",
    "type": "SYSTEM_DEFINED",
    "models": [{"modelArn": "arn:aws:bedrock:ap-northeast-1::foundation-model/anthropic.claude-sonnet-5-v1:0"}],
}


def _list_with(client, provider_class=BedrockManualProvider):
    provider = provider_class({})
    provider._create_control_client = lambda: client
    return provider.list_models()


def test_list_models_includes_gpt_oss_after_claude(connexion_client):
    """Claude(推論プロファイル)に続けて、基礎モデルのIDで直接呼べるモデル(gpt-oss等)を、絞り込まずに一覧に含める"""
    client = _control_client(
        [
            _summary(),
            _summary(modelId="openai.gpt-oss-120b-1:0", modelName="gpt-oss-120b"),
            _summary(modelId="openai.gpt-oss-safeguard-20b", modelName="GPT OSS Safeguard 20B"),
            {"modelId": "anthropic.claude-sonnet-5-v1:0", "modelLifecycle": {"status": "ACTIVE"}},
        ],
        [_CLAUDE_PROFILE])

    models = _list_with(client)

    assert [m.id for m in models] == [
        "global.anthropic.claude-sonnet-5", "openai.gpt-oss-20b-1:0", "openai.gpt-oss-120b-1:0",
        "openai.gpt-oss-safeguard-20b"], "no provider / model-type filter"

    gpt = models[1].to_dict()
    assert gpt == {
        "id": "openai.gpt-oss-20b-1:0",
        "name": "gpt-oss-20b",
        "description": "Type: FOUNDATION_MODEL | Status: ACTIVE",
        "type": "FOUNDATION_MODEL",
        "status": "ACTIVE",
        "models": [{"modelArn": "arn:aws:bedrock:ap-northeast-1::foundation-model/openai.gpt-oss-20b-1:0"}],
    }
    client.list_foundation_models.assert_called_once()
    client.list_inference_profiles.assert_called_once()


def test_list_models_without_gpt_oss(connexion_client):
    """基礎モデルにgpt-ossが無いリージョンでは、Claudeのみを返す"""
    client = _control_client([{"modelId": "anthropic.claude-sonnet-5-v1:0"}], [_CLAUDE_PROFILE])
    assert [m.id for m in _list_with(client)] == ["global.anthropic.claude-sonnet-5"]


def test_list_models_foundation_models_failure_keeps_claude(connexion_client):
    """基礎モデルの一覧が取得できない場合は、gpt-ossの追加とEOLの絞り込みをスキップし、Claudeの一覧は返す"""
    client = mock.Mock()
    client.list_foundation_models.side_effect = Exception("control plane unavailable")
    client.list_inference_profiles.return_value = {"inferenceProfileSummaries": [_CLAUDE_PROFILE]}

    assert [m.id for m in _list_with(client)] == ["global.anthropic.claude-sonnet-5"]


def test_list_models_read_timeout_is_provider_error(connexion_client):
    """list_inference_profilesがReadTimeoutErrorの場合は、timeoutのAiProviderErrorになる"""
    client = mock.Mock()
    client.list_foundation_models.return_value = {"modelSummaries": []}
    client.list_inference_profiles.side_effect = ReadTimeoutError(endpoint_url="https://bedrock.ap-northeast-1.amazonaws.com")

    with pytest.raises(AiProviderError) as excinfo:
        _list_with(client)
    assert excinfo.value.kind == KIND_TIMEOUT


def test_list_models_same_for_bedrock_cache(connexion_client):
    """bedrock-cacheでも、同じ一覧になる(経路はモデルIDで決まり、認証方式によらない)"""
    client = _control_client(
        [_summary(), {"modelId": "anthropic.claude-sonnet-5-v1:0", "modelLifecycle": {"status": "ACTIVE"}}],
        [_CLAUDE_PROFILE])
    assert [m.id for m in _list_with(client, BedrockCacheProvider)] == [
        "global.anthropic.claude-sonnet-5", "openai.gpt-oss-20b-1:0"]


def _gpt_profile(model_name, display_name, profile_id=None):
    """GPT本体の推論プロファイル(実機のlist_inference_profilesの形)"""
    return {
        "inferenceProfileId": profile_id or f"global.openai.{model_name}",
        "inferenceProfileName": display_name,
        "status": "ACTIVE",
        "type": "SYSTEM_DEFINED",
        "models": [{"modelArn": f"arn:aws:bedrock:ap-northeast-1::foundation-model/openai.{model_name}"}] * 2,
    }


def _gpt_summary(model_name):
    """GPT本体の基礎モデル(実機では、推論プロファイル経由のみ(INFERENCE_PROFILE)で、ON_DEMANDではない)"""
    return {
        "modelId": f"openai.{model_name}",
        "modelLifecycle": {"status": "ACTIVE"},
        "inferenceTypesSupported": ["INFERENCE_PROFILE"],
        "inputModalities": ["TEXT", "IMAGE"],
    }


def test_list_models_includes_gpt_profiles(connexion_client):
    """GPT本体は推論プロファイルから一覧に含める(モデル名にドットを含むものも)。基礎モデル側(ON_DEMANDでない)からは、重複して出さない"""
    client = _control_client(
        [
            _summary(),
            _gpt_summary("gpt-5.4"),
            _gpt_summary("gpt-6.3-astra"),
            {"modelId": "anthropic.claude-sonnet-5-v1:0", "modelLifecycle": {"status": "ACTIVE"}},
        ],
        [
            _CLAUDE_PROFILE,
            _gpt_profile("gpt-5.4", "Global OpenAI GPT 5.4"),
            _gpt_profile("gpt-6.3-astra", "Global OpenAI GPT-6.3 Astra"),
        ])

    models = _list_with(client)

    assert [m.id for m in models] == [
        "global.anthropic.claude-sonnet-5",
        "global.openai.gpt-5.4",
        "global.openai.gpt-6.3-astra",
        "openai.gpt-oss-20b-1:0",
    ]
    assert models[2].to_dict() == {
        "id": "global.openai.gpt-6.3-astra",
        "name": "Global OpenAI GPT-6.3 Astra",
        "description": "Type: SYSTEM_DEFINED | Status: ACTIVE",
        "type": "SYSTEM_DEFINED",
        "status": "ACTIVE",
        "models": _gpt_profile("gpt-6.3-astra", "")["models"],
    }


def test_list_models_excludes_gpt_profile_of_eol_or_unknown_model(connexion_client):
    """参照先のモデルがACTIVEでない(LEGACY・基礎モデルの一覧に無い)推論プロファイルは出さない"""
    client = _control_client(
        [
            _gpt_summary("gpt-5.4"),
            {"modelId": "openai.gpt-5.5", "modelLifecycle": {"status": "LEGACY"}},
        ],
        [
            _gpt_profile("gpt-5.4", "Global OpenAI GPT 5.4"),
            _gpt_profile("gpt-5.5", "Global OpenAI GPT 5.5"),
            _gpt_profile("gpt-oss-safeguard-20b", "Safeguard", profile_id="global.openai.gpt-oss-safeguard-20b"),
        ])
    assert [m.id for m in _list_with(client)] == ["global.openai.gpt-5.4"]


def _profile(profile_id, model_id):
    return {
        "inferenceProfileId": profile_id,
        "inferenceProfileName": profile_id,
        "status": "ACTIVE",
        "type": "SYSTEM_DEFINED",
        "models": [{"modelArn": f"arn:aws:bedrock:ap-northeast-1::foundation-model/{model_id}"}],
    }


def test_list_models_includes_every_provider(connexion_client):
    """プロバイダーを問わず、ACTIVEな推論プロファイルと、ON_DEMANDでACTIVEな基礎モデルをすべて出す(できる・できないはマニュアルに記載)"""
    summaries = [
        {"modelId": "amazon.nova-pro-v1:0", "modelLifecycle": {"status": "ACTIVE"}, "inferenceTypesSupported": ["INFERENCE_PROFILE"]},
        {"modelId": "xai.grok-4.6", "modelLifecycle": {"status": "ACTIVE"}, "inferenceTypesSupported": ["INFERENCE_PROFILE"]},
        # ON_DEMAND: 入出力の種類を問わない(埋め込み・音声も)
        _summary(modelId="qwen.qwen3-32b-v1:0", modelName="Qwen3 32B"),
        _summary(modelId="amazon.titan-embed-text-v2:0", modelName="Titan Embed", outputModalities=["EMBEDDING"]),
        _summary(modelId="mistral.voxtral-mini-3b-2507", modelName="Voxtral Mini", inputModalities=["SPEECH", "TEXT"]),
        # 基礎モデルのIDでは呼べない(INFERENCE_PROFILEのみ)ものは、基礎モデルとしては出さない(プロファイルから出る)
        _summary(modelId="openai.gpt-6-sol", inferenceTypesSupported=["INFERENCE_PROFILE"]),
        # ACTIVEでないものは出さない
        _summary(modelId="deepseek.old", modelLifecycle={"status": "LEGACY"}),
    ]
    profiles = [
        _profile("apac.amazon.nova-pro-v1:0", "amazon.nova-pro-v1:0"),
        _profile("global.xai.grok-4.6", "xai.grok-4.6"),
    ]
    client = _control_client(summaries, profiles)

    assert [m.id for m in _list_with(client)] == [
        "apac.amazon.nova-pro-v1:0", "global.xai.grok-4.6",
        "qwen.qwen3-32b-v1:0", "amazon.titan-embed-text-v2:0", "mistral.voxtral-mini-3b-2507"]


def test_list_models_follows_inference_profiles_pagination(connexion_client):
    """推論プロファイルの一覧がページに分かれている場合は、nextTokenをたどってすべて取得する"""
    client = mock.Mock()
    client.list_foundation_models.return_value = {"modelSummaries": [_gpt_summary("gpt-5.4"), _gpt_summary("gpt-6-sol")]}
    client.list_inference_profiles.side_effect = [
        {"inferenceProfileSummaries": [_gpt_profile("gpt-5.4", "A")], "nextToken": "page2"},
        {"inferenceProfileSummaries": [_gpt_profile("gpt-6-sol", "B")]},
    ]

    assert [m.id for m in _list_with(client)] == ["global.openai.gpt-5.4", "global.openai.gpt-6-sol"]
    assert client.list_inference_profiles.call_args_list == [mock.call(), mock.call(nextToken="page2")]


def test_complete_gpt_profile_goes_through_converse(connexion_client):
    """GPT本体の推論プロファイルID(global.openai.gpt-6.3-astra)は、Converse APIで呼び出す。cache_controlは取り除く"""
    provider, client = _provider_with_client()
    client.converse.return_value = _converse_response([{"text": "hi"}])

    request = _request(
        "global.openai.gpt-6.3-astra",
        messages=[{"role": "user", "content": [{"type": "text", "text": "hello", "cache_control": {"type": "ephemeral"}}]}])
    result = provider.complete(request)

    assert result.content == [{"type": "text", "text": "hi"}]
    client.invoke_model.assert_not_called()
    params = client.converse.call_args.kwargs
    assert params["modelId"] == "global.openai.gpt-6.3-astra"
    assert "cachePoint" not in json.dumps(params)


@pytest.mark.parametrize("model_id", [
    "apac.amazon.nova-pro-v1:0", "global.xai.grok-4.6", "global.moonshotai.kimi-k3",
])
def test_complete_non_claude_models_go_through_converse(connexion_client, model_id):
    """Claude以外のモデル(Nova・Grok・Kimi等)は、Converse APIで呼び出す(InvokeModelは呼ばない)"""
    provider, client = _provider_with_client()
    client.converse.return_value = _converse_response([{"text": "hi"}])

    result = provider.complete(_request(model_id))

    assert result.content == [{"type": "text", "text": "hi"}]
    client.invoke_model.assert_not_called()
    assert client.converse.call_args.kwargs["modelId"] == model_id


def test_complete_claude_still_uses_invoke_model(connexion_client):
    """Claudeは、従来どおりInvokeModelで呼び出す(Converse APIは呼ばない)"""
    provider, client = _provider_with_client()
    client.invoke_model.return_value = {
        "body": mock.Mock(read=lambda: json.dumps({
            "content": [{"type": "text", "text": "hi"}], "stop_reason": "end_turn",
            "usage": {"input_tokens": 1, "output_tokens": 1}}).encode()),
        "ResponseMetadata": {"HTTPStatusCode": 200},
    }

    provider.complete(_request("global.anthropic.claude-opus-5"))

    client.converse.assert_not_called()
    client.invoke_model.assert_called_once()


# ==================== 応答のツール名の補正(特殊トークンの混入など) ====================

_KNOWN_TOOLS = {"list-accessible-menus", "get_menu_list"}


@pytest.mark.parametrize("name, expected", [
    # 定義済みの名前は、そのまま
    ("list-accessible-menus", "list-accessible-menus"),
    # 特殊トークンが末尾に混ざった本物のツール名(実際に起きた事例)
    ("list-accessible-menus<|channel|>json", "list-accessible-menus"),
    ("get_menu_list<|constrain|>json", "get_menu_list"),
    ("  get_menu_list  ", "get_menu_list"),
    # 名前空間の接頭辞
    ("functions.get_menu_list", "get_menu_list"),
    ("functions.get_menu_list<|channel|>json", "get_menu_list"),
    # 定義済みの名前に一致しないものは、推測で別のツールにせず、そのまま
    ("container.exec", "container.exec"),
    ("list-accessible", "list-accessible"),
    ("LIST-ACCESSIBLE-MENUS", "LIST-ACCESSIBLE-MENUS"),
    ("other<|channel|>json", "other<|channel|>json"),
])
def test_repair_tool_name(connexion_client, name, expected):
    assert bedrock_converse.repair_tool_name(name, _KNOWN_TOOLS) == expected


def test_repair_tool_name_without_known_tools(connexion_client):
    """定義済みのツールが無い(toolsなし)場合は、補正しない"""
    assert bedrock_converse.repair_tool_name("list-accessible-menus<|channel|>json", None) == "list-accessible-menus<|channel|>json"
    assert bedrock_converse.repair_tool_name("x", set()) == "x"


def test_parse_converse_response_repairs_tool_name(connexion_client):
    """応答のtoolUseのツール名が、特殊トークン付きでも、定義済みの名前に直して返す。idと入力は変えない"""
    response = _converse_response([
        {"reasoningContent": {"reasoningText": {"text": "call"}}},
        {"toolUse": {"toolUseId": "tooluse_zVu", "name": "list-accessible-menus<|channel|>json", "input": {"a": 1}}},
        {"toolUse": {"toolUseId": "tooluse_other", "name": "container.exec", "input": {}}},
    ], stop_reason="tool_use")

    result = bedrock_converse.parse_converse_response(response, latency_ms=1, known_tool_names=_KNOWN_TOOLS)

    assert result.content == [
        {"type": "tool_use", "id": "tooluse_zVu", "name": "list-accessible-menus", "input": {"a": 1}},
        {"type": "tool_use", "id": "tooluse_other", "name": "container.exec", "input": {}},
    ]


def test_complete_converse_repairs_tool_name_using_request_tools(connexion_client):
    """プロバイダーは、リクエストのツール定義の名前を使って、応答のツール名を補正する"""
    provider, client = _provider_with_client()
    client.converse.return_value = _converse_response(
        [{"toolUse": {"toolUseId": "t1", "name": "list-accessible-menus<|channel|>json", "input": {}}}],
        stop_reason="tool_use")

    result = provider.complete(_request(
        "openai.gpt-oss-20b-1:0",
        tools=[{"name": "list-accessible-menus", "description": "d", "input_schema": {"type": "object", "properties": {}}}]))

    assert result.content[0]["name"] == "list-accessible-menus"
    assert result.stop_reason == "tool_use"
