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
AI Provider registry

システムとして利用可能なAIサービスの定義(ProviderSpec)を1か所で持ち、ai_service_idからプロバイダーを生成する。

AIサービスを追加するときは、プロバイダーを実装して、ここのProviderSpecの一覧へ追加する。
サービス一覧・入力欄・多言語ID・認証情報の入力チェックは、すべてここから参照される。

Holds the definitions (ProviderSpec) of the AI services available to the system in one place,
and creates a provider from an ai_service_id.

To add an AI service, implement a provider and add it to the ProviderSpec list here.
The service list, input forms, localization IDs and credential input checks are all referenced from here.
"""

from typing import Optional

from services.ai_assistant.providers.base import AiProvider, ProviderSpec
from services.ai_assistant.providers.bedrock_invoke import (
    BedrockCacheProvider,
    BedrockManualProvider,
    validate_bedrock_cache_credential_data,
    validate_bedrock_credential_data,
)


class UnsupportedAiServiceError(ValueError):
    """対応していないai_service_id / Unsupported ai_service_id"""
    pass


# システムとして利用可能なAIサービスの一覧(この並びがサービス一覧APIの並びになる)
#
# settings: credential_data入力フォームの定義。ここで定義したキー名でそのままcredential_dataに保存される
#   (例: apiKeyの値はcredential_data.apiKeyに入る)
# description_message_id / setting_title_message_ids: description / settings[].title を多言語化するためのメッセージID。
#   multi_lang.get_textはリクエストコンテキスト(Languageヘッダー)が必要なため、実際の多言語化はリクエスト処理時に行う
#
# List of AI services available to the system (this order becomes the order of the service list API)
#
# settings: definition of the credential_data input form. Saved into credential_data verbatim under these key names
#   (e.g. the value of apiKey ends up in credential_data.apiKey)
# description_message_id / setting_title_message_ids: message IDs to localize description / settings[].title.
#   multi_lang.get_text requires an active request context (Language header), so the actual localization happens at request time
_SPECS = (
    ProviderSpec(
        service_id="bedrock-cache",
        name="Amazon Bedrock (Login Cache)",
        description="AWS Login Cacheを使用し、トークンを自動更新する認証方式",
        settings={
            "apiKey": {
                "title": "認証情報（Login Cache）",
                "type": "password",
                "required": True,
            },
        },
        factory=BedrockCacheProvider,
        validate_credential_data=validate_bedrock_cache_credential_data,
        description_message_id="000-44001",
        setting_title_message_ids={
            "apiKey": "000-44002",
        },
        default_notes="AWS Login Cache (automatic token refresh)",
    ),
    ProviderSpec(
        service_id="bedrock",
        name="Amazon Bedrock",
        description="手動登録したアクセスキー等の固定Credentialを使用する認証方式",
        settings={
            "accessKeyId": {
                "title": "AWS Access Key ID",
                "type": "text",
                "required": True,
            },
            "secretAccessKey": {
                "title": "AWS Secret Access Key",
                "type": "password",
                "required": True,
            },
            "sessionToken": {
                "title": "AWS Session Token (optional for SSO)",
                "type": "password",
                "required": False,
            },
            "region": {
                "title": "AWS Region",
                "type": "text",
                "required": True,
            },
        },
        factory=BedrockManualProvider,
        validate_credential_data=validate_bedrock_credential_data,
        description_message_id="000-44003",
        setting_title_message_ids={
            "accessKeyId": "000-44004",
            "secretAccessKey": "000-44005",
            "sessionToken": "000-44006",
            "region": "000-44007",
        },
    ),
)

# ai_service_id -> ProviderSpec
_SPECS_BY_ID = {spec.service_id: spec for spec in _SPECS}


def list_specs() -> list:
    """
    システムとして利用可能なAIサービスの定義(ProviderSpec)の一覧を返す

    Return the list of definitions (ProviderSpec) of the AI services available to the system
    """
    return list(_SPECS)


def get_spec(ai_service_id: str) -> Optional[ProviderSpec]:
    """
    ai_service_idに対応するAIサービスの定義を返す(無い場合はNone)

    Return the AI service definition for the ai_service_id (None if there is none)
    """
    return _SPECS_BY_ID.get(ai_service_id)


def ensure_supported(ai_service_id: str) -> None:
    """
    ai_service_idが対応しているものかを確認する(認証情報の取得より前に、未対応のIDを弾くために使う)

    Check that the ai_service_id is supported (used to reject an unsupported ID before fetching the credential)

    Raises:
        UnsupportedAiServiceError: 対応していない場合
    """
    if ai_service_id not in _SPECS_BY_ID:
        raise UnsupportedAiServiceError(f"Unsupported ai_service_id: {ai_service_id}")


def create_provider(ai_service_id: str, credential_data: dict) -> AiProvider:
    """
    認証情報(credential_data)からプロバイダーを生成する

    Create a provider from the credential data

    Raises:
        UnsupportedAiServiceError: 対応していないai_service_idの場合
    """
    ensure_supported(ai_service_id)
    return _SPECS_BY_ID[ai_service_id].factory(credential_data)
