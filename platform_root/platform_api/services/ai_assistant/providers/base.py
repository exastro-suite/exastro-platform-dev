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
AI Provider base

生成AIサービス(Amazon Bedrock等)ごとの差異を吸収するための共通の型と抽象クラス。

会話履歴・ツール定義・応答のcontentブロック・stop_reasonは、すべてAnthropic Messages形式(=正規形)で扱う。
各サービス固有の形式への変換は、AiProviderの実装クラスの内部で完結させる。

このモジュールは、特定のAIサービスのライブラリ(boto3等)に依存しない。

Common types and abstract classes that absorb the differences between generative AI services (Amazon Bedrock, etc.).

Conversation history, tool definitions, response content blocks and stop_reason are all handled in the
Anthropic Messages format (the canonical form). Conversion to/from each service's own format is
completed inside each AiProvider implementation.

This module does not depend on any AI service library (boto3, etc.).
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Callable, ClassVar, Optional


# ---------------------------------------------------------------------------
# 入力 / Input
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class CompletionRequest:
    """
    応答生成のリクエスト(正規形 = Anthropic Messages形式)

    messages/system/toolsは、呼び出し元(conversation_service)が次の状態にして渡す。
      - "_"始まりのキー(内部管理用メタデータ)は除去済み
      - cache_control(Prompt Caching)は付与済み
    cache_controlに対応しないサービス/モデル向けの除去・変換は、各providerの責務とする。

    max_tokensの再試行(上限値への差し替え)は、dataclasses.replace(request, max_tokens=...)で行う。

    Request to generate a response (canonical form = Anthropic Messages format).

    The caller (conversation_service) passes messages/system/tools in the following state:
      - keys starting with "_" (internal metadata) have already been removed
      - cache_control (Prompt Caching) has already been attached
    Removing/converting cache_control for services/models that do not support it is each provider's responsibility.

    Retrying max_tokens (substituting the limit) is done with dataclasses.replace(request, max_tokens=...).
    """

    model_id: str
    messages: list
    max_tokens: int
    # systemブロック配列(例: [{"type": "text", "text": "...", "cache_control": {...}}])。無い場合はNone
    # System block array. None when there is no system prompt
    system: Optional[list] = None
    # ツール定義(name / description / input_schema)。無い場合はNone
    # Tool definitions. None when no tools are used
    tools: Optional[list] = None


# ---------------------------------------------------------------------------
# 出力 / Output
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Usage:
    """
    トークン使用量(正規形)。キャッシュ情報が無いサービスでは、キャッシュ関連は0とする

    Token usage (canonical form). Cache-related fields are 0 for services that have no cache information
    """

    input_tokens: int
    output_tokens: int
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass(frozen=True)
class CompletionResult:
    """
    応答生成の結果

    Result of generating a response
    """

    # 応答のcontentブロック一覧(text/tool_use/thinking等)。tool_useを取りこぼさないよう、丸ごと保持する
    # List of response content blocks (text/tool_use/thinking, etc.). Kept as a whole so that tool_use is never dropped
    content: list
    stop_reason: Optional[str]
    usage: Usage
    # AIサービスが返したHTTPステータスコード(得られない場合はNone)。呼び出し元のリトライ判断のためにそのまま返す
    # HTTP status code returned by the AI service (None if unavailable). Passed through as-is for the caller's retry decision
    http_status: Optional[int]
    # AIサービスへの呼び出しのみの所要時間(ミリ秒)。変換処理などは含めない
    # Elapsed time (ms) of the call to the AI service only, excluding conversion etc.
    latency_ms: int


@dataclass(frozen=True)
class ModelInfo:
    """
    利用可能なモデルの情報(モデル一覧APIの要素と同じ項目)

    Information about an available model (same fields as an element of the model list API)
    """

    id: str
    name: str
    description: str
    type: str
    status: str
    models: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "type": self.type,
            "status": self.status,
            "models": self.models,
        }


@dataclass(frozen=True)
class VerifyResult:
    """
    認証情報の検証結果

    Result of verifying a credential
    """

    valid: bool
    message: str
    # サービス固有の付加情報(例: account_id / user_id / arn)
    # Service-specific additional information (e.g. account_id / user_id / arn)
    details: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"valid": self.valid, "message": self.message, **self.details}


@dataclass(frozen=True)
class CredentialValidationError:
    """
    認証情報の登録・更新時の、サービス固有の入力チェックのエラー

    呼び出し元(controller)がmessage_idでBadRequestを組み立てる。

    Error from the service-specific input check when registering/updating a credential.
    The caller (controller) builds a BadRequest from message_id.
    """

    message_id: str
    default_message: str


# ---------------------------------------------------------------------------
# エラー / Errors
# ---------------------------------------------------------------------------
# AiProviderError.kind
#   upstream            : AIサービスがHTTPエラーとして返したエラー(max_tokens超過を除く)
#   max_tokens_exceeded : max_tokensがモデルの上限を超えた(上限値をmax_tokens_limitに持つ)
#   timeout             : AIサービスへのリクエストがタイムアウトした(HTTPステータスなし)
#   connection          : タイムアウト以外の接続エラー(DNS失敗等。HTTPステータスなし)
# auth / rate_limit / context_overflow 等は、必要になったPhaseで追加する
#   upstream            : error returned by the AI service as an HTTP error (except max_tokens exceeded)
#   max_tokens_exceeded : max_tokens exceeded the model's limit (the limit is held in max_tokens_limit)
#   timeout             : request to the AI service timed out (no HTTP status)
#   connection          : connection error other than timeout (e.g. DNS failure; no HTTP status)
# auth / rate_limit / context_overflow, etc. will be added in the Phase where they become necessary
KIND_UPSTREAM = "upstream"
KIND_MAX_TOKENS_EXCEEDED = "max_tokens_exceeded"
KIND_TIMEOUT = "timeout"
KIND_CONNECTION = "connection"

AI_PROVIDER_ERROR_KINDS = frozenset({
    KIND_UPSTREAM,
    KIND_MAX_TOKENS_EXCEEDED,
    KIND_TIMEOUT,
    KIND_CONNECTION,
})


class AiProviderError(Exception):
    """
    AIサービスの呼び出しで発生したエラー(サービス固有の例外をプロバイダー内で変換したもの)

    メッセージIDへの対応づけ(500-45001等)は、呼び出し元(conversation_service)が行う。

    Attributes:
        kind: エラーの種類(AI_PROVIDER_ERROR_KINDSのいずれか)
        message: 上流のエラーメッセージ(無い場合は例外の文字列表現)
        http_status: 上流が返したHTTPステータスコード(得られない場合はNone。既定値は呼び出し元が決める)
        code: 上流のエラーコード(例: ValidationException)。無い場合はNone
        max_tokens_limit: kindがmax_tokens_exceededの場合の、モデルのmax_tokens上限値

    Error that occurred when calling an AI service (a service-specific exception converted inside the provider).

    Mapping to message IDs (500-45001, etc.) is done by the caller (conversation_service).

    Attributes:
        kind: kind of error (one of AI_PROVIDER_ERROR_KINDS)
        message: upstream error message (the string form of the exception if none)
        http_status: HTTP status code returned upstream (None if unavailable; the caller decides the default)
        code: upstream error code (e.g. ValidationException); None if absent
        max_tokens_limit: the model's max_tokens limit when kind is max_tokens_exceeded
    """

    def __init__(
        self,
        kind: str,
        message: str,
        *,
        http_status: Optional[int] = None,
        code: Optional[str] = None,
        max_tokens_limit: Optional[int] = None,
    ):
        if kind not in AI_PROVIDER_ERROR_KINDS:
            raise ValueError(f"Unknown AiProviderError kind: {kind}")
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.http_status = http_status
        self.code = code
        self.max_tokens_limit = max_tokens_limit


# ---------------------------------------------------------------------------
# プロバイダー / Provider
# ---------------------------------------------------------------------------
class AiProvider(ABC):
    """
    AIサービスごとのアダプターの抽象クラス

    1つのインスタンスは、1回分の認証情報(credential_data)に紐づく。
    サービス固有のエラーは、AiProviderErrorに変換して送出する。

    Abstract class for per-AI-service adapters.

    One instance is bound to one set of credential data (credential_data).
    Service-specific errors are converted to AiProviderError and raised.
    """

    service_id: ClassVar[str]

    @abstractmethod
    def complete(self, request: CompletionRequest) -> CompletionResult:
        """
        応答を生成する

        Raises:
            AiProviderError: AIサービスの呼び出しに失敗した場合
        """

    @abstractmethod
    def list_models(self) -> list:
        """
        利用可能なモデルの一覧(ModelInfoのlist)を返す

        Raises:
            AiProviderError: AIサービスの呼び出しに失敗した場合
        """

    @abstractmethod
    def verify(self) -> VerifyResult:
        """
        認証情報を検証する(検証に失敗した場合も例外ではなく、valid=FalseのVerifyResultで返す)
        """

    def refreshed_credential_data(self) -> Optional[dict]:
        """
        呼び出し中に更新された認証情報を、DBへの書き戻し用のcredential_dataの形で返す

        更新が無い場合はNone。bedrock-cacheの自動更新トークン用で、それ以外のサービスは常にNone。
        呼び出すたびに、その時点の更新分を返す(返した後に消えることはない)。呼び出し側は、1回の呼び出しにつき1回だけ取り出してDBへ書き戻す。

        Return the credential updated during the call, in the credential_data form for writing back to the DB.

        None if there was no update. Meant for bedrock-cache's auto-refreshed token; always None for other services.
        Each call returns the update as of that moment (it is not cleared after being returned). The caller takes it once per call and writes it back to the DB.
        """
        return None


@dataclass(frozen=True)
class ProviderSpec:
    """
    AIサービスの定義(registryが一覧として保持する)

    settingsは、credential_dataの入力欄の定義。ここで定義したキー名でそのままcredential_dataに保存される。
    多言語化するメッセージIDは、description_message_id / setting_title_message_idsで持つ
    (リクエストコンテキストが必要なため、実際の多言語化はリクエスト処理時に行う)。

    Definition of an AI service (held as a list by the registry).

    settings defines the credential_data input form; values are saved into credential_data verbatim under
    these key names. Message IDs used for localization are held in description_message_id /
    setting_title_message_ids (the actual localization happens at request time since it needs the request context).
    """

    service_id: str
    name: str
    description: str
    settings: dict
    # credential_dataからプロバイダーを生成する
    # Create a provider from credential_data
    factory: Callable[[dict], AiProvider]
    # 登録・更新時のサービス固有の入力チェック。問題が無ければNone
    # Service-specific input check on register/update. None if there is no problem
    validate_credential_data: Callable[[dict], Optional[CredentialValidationError]]
    description_message_id: Optional[str] = None
    # settingsのキー名 -> titleのメッセージID
    # settings key name -> message ID of its title
    setting_title_message_ids: dict = field(default_factory=dict)
    # 認証情報の登録時にnotesが未指定の場合に使う既定値(無い場合はNone)
    # Default value used when notes is not specified at credential registration (None if there is none)
    default_notes: Optional[str] = None
