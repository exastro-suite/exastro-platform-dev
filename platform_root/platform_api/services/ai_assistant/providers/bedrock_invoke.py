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
Amazon Bedrock (InvokeModel / Anthropic Messages形式) のプロバイダー

ai_service_id が bedrock-cache / bedrock の場合に、Claude(Anthropic Messages形式)をInvokeModelで呼び出す。
もともと conversation_service.create_completion に書かれていたBedrock呼び出し部を、挙動を変えずに移したもの。

Provider for Amazon Bedrock (InvokeModel / Anthropic Messages format).

Calls Claude (Anthropic Messages format) through InvokeModel when ai_service_id is bedrock-cache / bedrock.
This is the Bedrock call part that was originally written in conversation_service.create_completion, moved without changing behavior.
"""

import json
import os
import re
import time
from typing import Optional

import boto3
from botocore.config import Config
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConnectTimeoutError,
    ReadTimeoutError,
)

from services.ai_assistant.aws_session_manager import (
    create_bedrock_session_from_credential_data,
)
from services.ai_assistant.providers import bedrock_converse
from services.ai_assistant.providers.base import (
    AiProvider,
    AiProviderError,
    CompletionRequest,
    CompletionResult,
    CredentialValidationError,
    KIND_CONNECTION,
    KIND_MAX_TOKENS_EXCEEDED,
    KIND_TIMEOUT,
    KIND_UPSTREAM,
    ModelInfo,
    Usage,
    VerifyResult,
)

import globals

# Anthropic Messages API(Bedrock InvokeModel経由)のバージョン指定
# Version specifier of the Anthropic Messages API (via Bedrock InvokeModel)
ANTHROPIC_VERSION = "bedrock-2023-05-31"


def _extract_max_tokens_limit(message: str) -> Optional[int]:
    """
    BedrockのValidationExceptionのメッセージから、モデルのmaxTokens上限を抽出する

    Extract the model's maxTokens limit from a Bedrock ValidationException message

    Args:
        message: エラーメッセージ

    Returns:
        Optional[int]: 上限値(見つからない場合はNone)
    """
    m = re.search(r"model limit of (\d+)", message or "")
    return int(m.group(1)) if m else None


def _is_valid_bedrock_cache_api_key(api_key) -> bool:
    """
    bedrock-cacheのcredential_data.apiKeyが、idTokenを含む有効なキャッシュファイルJSON文字列かを確認する

    Verify that credential_data.apiKey for bedrock-cache is a valid cache-file JSON string containing idToken

    Args:
        api_key: credential_data.get("apiKey")の値

    Returns:
        bool
    """
    if not isinstance(api_key, str) or not api_key:
        return False

    try:
        parsed = json.loads(api_key)
    except (TypeError, ValueError):
        return False

    return isinstance(parsed, dict) and "idToken" in parsed


def validate_bedrock_cache_credential_data(credential_data: dict) -> Optional[CredentialValidationError]:
    """
    bedrock-cacheの認証情報の登録・更新時の入力チェック

    apiKeyにログインキャッシュファイルの内容(JSON文字列)が渡されているかを確認する。

    Input check when registering/updating a bedrock-cache credential.
    Verify that apiKey contains the login cache file content (a JSON string).
    """
    if not _is_valid_bedrock_cache_api_key(credential_data.get("apiKey")):
        return CredentialValidationError(
            message_id="400-25009",
            default_message=(
                "bedrock-cacheのapiKeyには、idTokenを含むキャッシュファイル全体のJSON文字列を指定してください。"
                "~/.aws/login/cache/*.json ファイルの内容全体を、そのままapiKeyの値として渡してください。"
            ),
        )
    return None


def validate_bedrock_credential_data(credential_data: dict) -> Optional[CredentialValidationError]:
    """
    bedrock(手動Credential)の認証情報の登録・更新時の入力チェック

    regionはフォールバックのデフォルト値を持たないため必須とする。

    Input check when registering/updating a bedrock (manual credential) credential.
    region has no fallback default, so it is required.
    """
    if not credential_data.get("region"):
        return CredentialValidationError(
            message_id="400-25016",
            default_message="bedrockはcredential_data.regionの指定が必須です。",
        )
    return None


def _boto_client_config() -> Config:
    """
    環境変数のタイムアウト・リトライ設定からbotocoreのConfigを作る

    Build a botocore Config from the timeout/retry settings in the environment variables
    """
    read_timeout = int(os.getenv("AI_ASSISTANT_READ_TIMEOUT", "300"))
    connect_timeout = int(os.getenv("AI_ASSISTANT_CONNECT_TIMEOUT", "30"))
    max_attempts = int(os.getenv("AI_ASSISTANT_MAX_ATTEMPTS", "1"))
    return Config(
        read_timeout=read_timeout,
        connect_timeout=connect_timeout,
        retries={"max_attempts": max_attempts, "mode": "standard"},
    )


def _list_foundation_models(bedrock_client) -> Optional[list]:
    """
    基礎モデルの一覧(modelSummaries)を取得する

    EOLの絞り込みと、Converse APIのモデルの追加に使う。取得に失敗した場合はNoneを返し、
    それらをスキップして処理を続ける(モデル一覧の取得自体はエラーにしない)。

    Args:
        bedrock_client: Bedrock client

    Returns:
        Optional[list]: modelSummariesのlist（取得失敗時は None）
    """
    try:
        response = bedrock_client.list_foundation_models()
    except Exception as e:
        globals.logger.warning(
            f"list_foundation_models failed; skip EOL filtering: {e}"
        )
        return None

    return response.get("modelSummaries", [])


def _get_active_model_ids(model_summaries: Optional[list]) -> Optional[set]:
    """
    ACTIVE な基礎モデル ID を取り出す（EOL フィルタリング用）

    Args:
        model_summaries: modelSummariesのlist（取得失敗時は None）

    Returns:
        Optional[set]: ACTIVE なモデル ID の集合（取得失敗時は None）
    """
    if model_summaries is None:
        return None

    active = set()
    for m in model_summaries:
        lifecycle = (m.get("modelLifecycle") or {}).get("status")
        if lifecycle and lifecycle != "ACTIVE":
            continue
        model_id = m.get("modelId")
        if model_id:
            active.add(model_id)

    globals.logger.debug(f"Found {len(active)} ACTIVE foundation models")
    return active


def _model_id_from_arn(arn: str) -> Optional[str]:
    """
    ARN から modelId を抽出

    Args:
        arn: モデル ARN

    Returns:
        Optional[str]: モデル ID
    """
    if not arn:
        return None
    return arn.rsplit("/", 1)[-1]


def _is_profile_usable(profile: dict, active_model_ids: Optional[set]) -> bool:
    """
    推論プロファイルが利用可能か判定

    Args:
        profile: 推論プロファイル
        active_model_ids: ACTIVE なモデル ID の集合（None の場合はチェックスキップ）

    Returns:
        bool: 利用可能なら True
    """
    # ステータスチェック
    if profile.get("status") != "ACTIVE":
        return False

    # EOL チェック不可の場合は許可
    if active_model_ids is None:
        return True

    # 参照先モデルが全て ACTIVE か確認
    for model in profile.get("models", []):
        arn = model.get("modelArn")
        if arn:
            model_id = _model_id_from_arn(arn)
            if model_id not in active_model_ids:
                globals.logger.info(
                    f"Exclude inference profile {profile.get('inferenceProfileId')} "
                    f"(EOL model: {model_id})"
                )
                return False

    return True


def _list_inference_profiles(bedrock_client) -> list:
    """
    推論プロファイルの一覧(inferenceProfileSummaries)を、すべてのページから取得する

    Args:
        bedrock_client: bedrock(コントロールプレーン)クライアント

    Returns:
        list: inferenceProfileSummariesのlist
    """
    profiles = []
    next_token = None
    while True:
        kwargs = {"nextToken": next_token} if next_token else {}
        response = bedrock_client.list_inference_profiles(**kwargs)
        profiles.extend(response.get("inferenceProfileSummaries") or [])

        next_token = response.get("nextToken")
        if not next_token:
            return profiles


def _list_profile_models(bedrock_client, active_model_ids: Optional[set]) -> list:
    """
    使用可能な推論プロファイル(Claude・GPT・Nova等、プロバイダーは問わない)をModelInfoの一覧で返す

    モデルによって、InvokeModel(Claude)かConverse API(それ以外)かが決まる。できる・できない(画像・文書の可否など)は
    絞り込まずに、すべて出す(利用者向けのマニュアルに記載する)。

    Args:
        bedrock_client: bedrock(コントロールプレーン)クライアント
        active_model_ids: ACTIVE なモデル ID の集合（None の場合は EOL のチェックをスキップ）

    Returns:
        list: ModelInfoのlist
    """
    model_list = []
    for item in _list_inference_profiles(bedrock_client):
        # EOL チェック
        if not _is_profile_usable(item, active_model_ids):
            continue

        # モデル情報を整形
        model_id = item.get("inferenceProfileId")
        model_name = item.get("inferenceProfileName", model_id)
        status = item.get("status", "UNKNOWN")
        profile_type = item.get("type", "UNKNOWN")

        model_list.append(ModelInfo(
            id=model_id,
            name=model_name,
            description=f"Type: {profile_type} | Status: {status}",
            type=profile_type,
            status=status,
            models=item.get("models", []),
        ))

    return model_list


def _is_on_demand_foundation_model(model_summary: dict) -> bool:
    """
    list_foundation_modelsの要素が、基礎モデルのIDで直接呼び出せる(ON_DEMAND)、ACTIVEなモデルか

    ライフサイクルが未設定の場合は、ACTIVEとみなす。推論プロファイル経由のみ(INFERENCE_PROFILE)のモデルは、
    基礎モデルのIDでは呼び出せないため含めない(推論プロファイルの一覧から出る)。

    Whether an element of list_foundation_models is an ACTIVE model that can be called directly by its foundation model ID (ON_DEMAND).
    """
    if not model_summary.get("modelId"):
        return False
    if "ON_DEMAND" not in (model_summary.get("inferenceTypesSupported") or []):
        return False

    lifecycle = (model_summary.get("modelLifecycle") or {}).get("status")
    return not lifecycle or lifecycle == "ACTIVE"


def _list_foundation_models_on_demand(model_summaries: Optional[list]) -> list:
    """
    基礎モデルの一覧から、基礎モデルのIDで直接呼び出せるモデル(gpt-oss、Qwen、DeepSeek、Mistral等)をModelInfoの一覧で返す

    これらのモデルは推論プロファイルの一覧には出ず、基礎モデルの一覧(ON_DEMAND)にのみ出る。
    できる・できない(チャット用か、画像・文書の可否など)は絞り込まずに、すべて出す(利用者向けのマニュアルに記載する)。

    Args:
        model_summaries: list_foundation_modelsのmodelSummaries（取得失敗時は None）

    Returns:
        list: ModelInfoのlist
    """
    model_list = []
    for summary in model_summaries or []:
        if not _is_on_demand_foundation_model(summary):
            continue

        model_id = summary["modelId"]
        model_arn = summary.get("modelArn")
        model_list.append(ModelInfo(
            id=model_id,
            name=summary.get("modelName") or model_id,
            description="Type: FOUNDATION_MODEL | Status: ACTIVE",
            type="FOUNDATION_MODEL",
            status="ACTIVE",
            models=[{"modelArn": model_arn}] if model_arn else [],
        ))

    return model_list


def _list_models(bedrock_client) -> list:
    """
    使用可能なモデルの一覧(すべての推論プロファイル + 基礎モデルのIDで直接呼べるモデル)を返す

    Args:
        bedrock_client: bedrock(コントロールプレーン)クライアント

    Returns:
        list: ModelInfoのlist
    """
    # EOL フィルタリングと、基礎モデルのIDで直接呼べるモデルの抽出用に、基礎モデル一覧を取得
    model_summaries = _list_foundation_models(bedrock_client)
    active_model_ids = _get_active_model_ids(model_summaries)

    models = _list_profile_models(bedrock_client, active_model_ids)
    models.extend(_list_foundation_models_on_demand(model_summaries))
    return models


def _to_provider_error(e: ClientError) -> AiProviderError:
    """
    BedrockがHTTPエラーとして返したClientErrorを、AiProviderErrorに変換する(InvokeModel / Converse共通)

    max_tokensがモデルの実際の上限を超えるとBedrockはValidationExceptionを返す。
    メッセージから上限値("model limit of {N}")を抽出できた場合のみ、再試行可能なエラーとして区別する。

    Convert a ClientError returned by Bedrock as an HTTP error to an AiProviderError (common to InvokeModel / Converse).
    If max_tokens exceeds the model's actual limit, Bedrock returns a ValidationException.
    Distinguish it as a retryable error only when the limit ("model limit of {N}") can be extracted from the message.
    """
    error_info = e.response.get("Error", {})
    error_code = error_info.get("Code", "Unknown")
    error_message = error_info.get("Message", str(e))
    http_status = e.response.get("ResponseMetadata", {}).get("HTTPStatusCode")

    limit = _extract_max_tokens_limit(error_message) if error_code == "ValidationException" else None
    if limit is not None:
        return AiProviderError(
            KIND_MAX_TOKENS_EXCEEDED,
            error_message,
            http_status=http_status,
            code=error_code,
            max_tokens_limit=limit,
        )

    return AiProviderError(
        KIND_UPSTREAM,
        error_message,
        http_status=http_status,
        code=error_code,
    )


class _BedrockInvokeProvider(AiProvider):
    """
    Bedrock InvokeModel方式の共通処理(認証方式の違いはbedrock-runtimeクライアントの生成のみ)

    クライアントは最初の呼び出し時に1回だけ生成し、max_tokensの再試行を含む複数回の呼び出しで使い回す。

    Common processing for the Bedrock InvokeModel method (the authentication methods differ only in how
    the bedrock-runtime client is created).

    The client is created once on the first call and reused across multiple calls, including max_tokens retries.
    """

    def __init__(self, credential_data: dict):
        self._credential_data = credential_data
        self._runtime_client = None

    def _create_runtime_client(self):
        """bedrock-runtimeクライアントを生成する / Create the bedrock-runtime client"""
        raise NotImplementedError

    def _get_runtime_client(self):
        if self._runtime_client is None:
            self._runtime_client = self._create_runtime_client()
        return self._runtime_client

    def complete(self, request: CompletionRequest) -> CompletionResult:
        # モデルによって呼び出し方を振り分ける。Claude(anthropic)は従来どおりInvokeModel、それ以外(GPT・Nova・Grok等)はConverse API
        # Choose how to call by model: Claude (anthropic) via InvokeModel as before, all others (GPT, Nova, Grok, etc.) via the Converse API
        try:
            client = self._get_runtime_client()
            if bedrock_converse.is_converse_model(request.model_id):
                return self._call_converse(client, request)
            return self._call_invoke_model(client, request)

        except ClientError as e:
            raise _to_provider_error(e) from e

        except (ReadTimeoutError, ConnectTimeoutError) as e:
            raise AiProviderError(KIND_TIMEOUT, str(e)) from e

        except BotoCoreError as e:
            raise AiProviderError(KIND_CONNECTION, str(e)) from e

    def _call_converse(self, client, request: CompletionRequest) -> CompletionResult:
        """Converse APIで応答を生成する(Claude以外のモデル) / Generate a response via the Converse API (models other than Claude)"""
        params = bedrock_converse.build_converse_params(request)

        request_start = time.monotonic()
        raw_response = client.converse(**params)
        latency_ms = round((time.monotonic() - request_start) * 1000)

        # モデルが返したツール名に特殊トークンが混ざることがあるため、定義済みのツール名に直す
        # The tool name the model returns may contain special tokens, so fix it to a defined tool name
        known_tool_names = {tool["name"] for tool in request.tools or [] if tool.get("name")}
        return bedrock_converse.parse_converse_response(raw_response, latency_ms, known_tool_names)

    def _call_invoke_model(self, client, request: CompletionRequest) -> CompletionResult:
        """InvokeModel(Anthropic Messages形式)で応答を生成する(Claude) / Generate a response via InvokeModel (Anthropic Messages format) (Claude)"""
        # Anthropic Messages API(Bedrock InvokeModel経由)のリクエストボディ。amazon_bedrock.jsのthis.modelと同じ形式に揃えている
        # Anthropic Messages API request body (via Bedrock InvokeModel), matching the same shape as amazon_bedrock.js's this.model
        request_body = {
            "anthropic_version": ANTHROPIC_VERSION,
            "max_tokens": request.max_tokens,
            "messages": request.messages,
        }
        if request.system:
            request_body["system"] = request.system
        # 会話作成時にtoolsが指定されている場合のみ付与する（amazon_bedrock.jsのthis.model.tools/tool_choiceと同様）
        # Only attach tools when specified at conversation creation (matching this.model.tools/tool_choice in amazon_bedrock.js)
        if request.tools:
            request_body["tools"] = request.tools
            request_body["tool_choice"] = {"type": "auto"}

        request_start = time.monotonic()
        raw_response = client.invoke_model(
            modelId=request.model_id,
            body=json.dumps(request_body),
            contentType="application/json",
            accept="application/json",
        )
        latency_ms = round((time.monotonic() - request_start) * 1000)

        # AIサービスが返したHTTPステータスコードをそのまま呼び出し元に返す
        # （呼び出し側でステータスコードに基づくリトライ判断ができるようにするため）
        # Return the HTTP status code the AI service returned as-is (so the caller can decide on retries based on it)
        http_status = raw_response.get("ResponseMetadata", {}).get("HTTPStatusCode")

        response = json.loads(raw_response["body"].read())

        # 応答のcontentブロック一覧（text/tool_use/thinking等）。toolsを渡した場合、モデルはtool_useブロックで応答することがあるため、
        # text以外のブロックも含めて丸ごと保持する（textのみ抜き出すと呼び出し側でtool呼び出しが消えてしまう）
        # The response's content blocks (text/tool_use/thinking, etc.). When tools are passed, the model may respond with a tool_use block,
        # so keep all blocks (not just text) — extracting only text would silently drop tool calls.
        usage = response["usage"]
        return CompletionResult(
            content=response.get("content", []),
            stop_reason=response.get("stop_reason"),
            usage=Usage(
                input_tokens=usage["input_tokens"],
                output_tokens=usage["output_tokens"],
                # Prompt Cachingが有効な場合にBedrockが追加で返すusageフィールド。
                # キャッシュ書き込み/ヒットが発生していない場合は含まれないため、デフォルト0にする
                # Additional usage fields Bedrock returns when Prompt Caching is active.
                # Absent when no cache write/read occurred, so default to 0
                cache_creation_input_tokens=usage.get("cache_creation_input_tokens", 0),
                cache_read_input_tokens=usage.get("cache_read_input_tokens", 0),
            ),
            http_status=http_status,
            latency_ms=latency_ms,
        )

    def _create_control_client(self):
        """bedrock(コントロールプレーン。モデル一覧用)クライアントを生成する / Create the bedrock (control plane, for the model list) client"""
        raise NotImplementedError

    def list_models(self) -> list:
        try:
            bedrock_client = self._create_control_client()
            return _list_models(bedrock_client)

        except ReadTimeoutError as e:
            # 現行の挙動を保つため、タイムアウトとして区別するのはReadTimeoutErrorのみ。
            # それ以外の例外は変換せず、そのまま呼び出し元へ伝播する
            # To keep the current behavior, only ReadTimeoutError is distinguished as a timeout.
            # Any other exception is not converted and propagates to the caller as-is
            raise AiProviderError(KIND_TIMEOUT, str(e)) from e


class BedrockCacheProvider(_BedrockInvokeProvider):
    """
    AWS Login Cache方式（DBから取得した認証情報で、トークンを自動更新する）

    Bedrock via AWS Login Cache (credentials from the DB, with automatic token refresh)
    """

    service_id = "bedrock-cache"

    def __init__(self, credential_data: dict):
        super().__init__(credential_data)
        self._aws_session = None

    def _get_aws_session(self, cache_data: dict):
        """
        AWS Login Cacheのセッションを返す(最初に1回だけ生成し、以降は使い回す。トークンの自動更新もこのセッションが持つ)

        Return the AWS Login Cache session (created once on first use and reused afterwards; this session also holds the auto-refreshed token)
        """
        if self._aws_session is None:
            self._aws_session = create_bedrock_session_from_credential_data(
                credential_data=cache_data,
                region=cache_data.get("region"),
            )
        return self._aws_session

    def _create_runtime_client(self):
        globals.logger.debug("Using AWS login cache credential for Bedrock authentication")

        # credential_data.apiKeyにキャッシュファイル全体のJSON文字列が入っているので展開する
        # credential_data.apiKey holds the entire cache-file content as a JSON string, so unwrap it
        cache_data = json.loads(self._credential_data["apiKey"])
        return self._get_aws_session(cache_data).get_bedrock_client()

    def _create_control_client(self):
        # AWS Login Cache使用（credential_data.apiKeyにキャッシュファイル全体のJSON文字列が入っている）
        # Use AWS Login Cache (credential_data.apiKey holds the entire cache-file content as a JSON string)
        try:
            cache_data = json.loads(self._credential_data.get("apiKey") or "")
        except (TypeError, ValueError):
            cache_data = None

        if not isinstance(cache_data, dict) or "idToken" not in cache_data:
            globals.logger.error(
                f"credential_data.apiKey does not contain a valid cache JSON with idToken. "
                f"Keys found: {list(self._credential_data.keys())}"
            )
            raise ValueError(
                "AWS Login Cache credential is missing idToken. "
                "Please re-register with the full cache file content."
            )

        return self._get_aws_session(cache_data)._session.client("bedrock")

    def verify(self) -> VerifyResult:
        try:
            # apiKeyにネストされたキャッシュファイルJSON文字列を展開する
            # Unwrap the cache-file JSON string nested under apiKey
            try:
                cache_data = json.loads(self._credential_data.get("apiKey") or "")
            except (TypeError, ValueError):
                cache_data = None

            if not isinstance(cache_data, dict):
                return VerifyResult(valid=False, message="apiKey does not contain a valid cache file JSON")

            # 必要なフィールドが存在するか確認
            required_fields = ["accessToken", "refreshToken", "idToken"]
            missing_fields = [f for f in required_fields if f not in cache_data]

            if missing_fields:
                return VerifyResult(valid=False, message=f"Missing required fields: {', '.join(missing_fields)}")

            # AWS Login Cacheセッションを作成して、STSで認証情報を検証
            aws_session = self._get_aws_session(cache_data)
            sts = aws_session._session.client("sts")
            identity = sts.get_caller_identity()

            return VerifyResult(
                valid=True,
                message="AWS Login Cache credential is valid",
                details={
                    "account_id": identity.get("Account"),
                    "user_id": identity.get("UserId"),
                    "arn": identity.get("Arn"),
                },
            )

        except Exception as e:
            globals.logger.error(f"AWS Login Cache verification failed: {e}", exc_info=True)
            return VerifyResult(valid=False, message=f"AWS Login Cache verification failed: {str(e)}")

    def refreshed_credential_data(self) -> Optional[dict]:
        if self._aws_session is None:
            return None

        latest_token = self._aws_session.get_current_token()
        if not latest_token:
            return None

        # credential_dataは{"apiKey": "<キャッシュファイルJSON文字列>"}の形で保存するので、更新後のトークンも同じ形にラップする
        # credential_data is stored as {"apiKey": "<cache-file JSON string>"}, so wrap the refreshed token the same way
        return {"apiKey": json.dumps(latest_token)}


class BedrockManualProvider(_BedrockInvokeProvider):
    """
    手動Credential方式（固定のアクセスキー等。トークンの自動更新は無い）

    Bedrock via manual credential (fixed access key, etc.; no automatic token refresh)
    """

    service_id = "bedrock"

    def _create_boto3_session(self):
        credential_data = self._credential_data
        return boto3.Session(
            aws_access_key_id=credential_data.get("accessKeyId"),
            aws_secret_access_key=credential_data.get("secretAccessKey"),
            aws_session_token=credential_data.get("sessionToken"),
            region_name=credential_data.get("region"),
        )

    def _create_runtime_client(self):
        globals.logger.debug("Using manual credential for Bedrock authentication")

        # タイムアウト・リトライ設定は環境変数から読み取る
        session = self._create_boto3_session()
        return session.client("bedrock-runtime", config=_boto_client_config())

    def _create_control_client(self):
        session = self._create_boto3_session()
        return session.client("bedrock", config=_boto_client_config())

    def verify(self) -> VerifyResult:
        try:
            session = self._create_boto3_session()
            sts = session.client("sts", config=_boto_client_config())
            identity = sts.get_caller_identity()

            return VerifyResult(
                valid=True,
                message="Credential is valid",
                details={
                    "account_id": identity.get("Account"),
                    "user_id": identity.get("UserId"),
                },
            )
        except Exception as e:
            return VerifyResult(valid=False, message=f"Credential verification failed: {str(e)}")
