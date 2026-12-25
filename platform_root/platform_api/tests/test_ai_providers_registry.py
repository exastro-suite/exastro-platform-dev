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
services/ai_assistant/providers/registry.py の単体テスト、および
users_service_controller._verify_by_service の未対応サービスの扱いのテスト

未対応のcredential_typeは、OpenAPIのenum(bedrock-cache / bedrock)で弾かれるためAPI経由では到達できない。
そのため、_verify_by_serviceを直接呼んで確認する。

globals.loggerの初期化のためだけに、各テストの引数にconnexion_clientを含める(HTTPリクエストは行わない)。
"""

import pytest

from controllers import users_service_controller
from services.ai_assistant.providers import registry
from services.ai_assistant.providers.bedrock_invoke import (
    BedrockCacheProvider,
    BedrockManualProvider,
)


# ==================== registry ====================

def test_create_provider_bedrock_cache(connexion_client):
    """bedrock-cacheはBedrockCacheProviderが生成され、認証情報(credential_data)を保持する"""
    provider = registry.create_provider("bedrock-cache", {"apiKey": "{}"})
    assert isinstance(provider, BedrockCacheProvider)
    assert provider.service_id == "bedrock-cache"


def test_create_provider_bedrock(connexion_client):
    """bedrockはBedrockManualProviderが生成される"""
    provider = registry.create_provider("bedrock", {"accessKeyId": "a", "secretAccessKey": "b", "region": "r"})
    assert isinstance(provider, BedrockManualProvider)
    assert provider.service_id == "bedrock"


def test_create_provider_does_not_connect(connexion_client):
    """プロバイダーの生成時にはAWSへ接続しない(クライアントは最初の呼び出し時に生成する)"""
    provider = registry.create_provider("bedrock", {"accessKeyId": "a", "secretAccessKey": "b", "region": "r"})
    assert provider._runtime_client is None
    assert provider.refreshed_credential_data() is None, "no update before any call"


@pytest.mark.parametrize("service_id", ["openai", "anthropic", "gemini", "", "unknown"])
def test_unsupported_service_is_rejected(connexion_client, service_id):
    """未対応のai_service_idは、UnsupportedAiServiceError(ValueErrorのサブクラス)で拒否される"""
    with pytest.raises(registry.UnsupportedAiServiceError):
        registry.ensure_supported(service_id)
    with pytest.raises(registry.UnsupportedAiServiceError):
        registry.create_provider(service_id, {})
    assert issubclass(registry.UnsupportedAiServiceError, ValueError)


# ==================== _verify_by_service ====================

@pytest.mark.parametrize("credential_type", ["openai", "anthropic", "unknown"])
def test_verify_by_service_unsupported(connexion_client, credential_type):
    """未対応のAIサービスは、「検証していないのに有効」とはせず、検証失敗(valid: false)として返す"""
    result = users_service_controller._verify_by_service(credential_type, {"apiKey": "dummy"})
    assert result == {
        "valid": False,
        "message": f"Validation not supported for service: {credential_type}",
    }


# ==================== サービス定義(ProviderSpec) ====================
# サービス一覧API(GET /ai-services)・認証情報の入力欄・多言語IDの元になる定義の内容を固定する。
# (以前はcontrollers/ai_assistant_service_controller.pyのAVAILABLE_AI_SERVICESにあった内容。
#  定義を変えるとAPIのレスポンスが変わるため、意図しない変更に気づけるようにしている)

def test_list_specs_order_and_ids(connexion_client):
    """サービス一覧の並びはbedrock-cache、bedrockの順(APIの並びになる)"""
    assert [spec.service_id for spec in registry.list_specs()] == ["bedrock-cache", "bedrock"]


def test_get_spec(connexion_client):
    """ai_service_idから定義を引ける。無い場合はNone"""
    assert registry.get_spec("bedrock").name == "Amazon Bedrock"
    assert registry.get_spec("bedrock-cache").name == "Amazon Bedrock (Login Cache)"
    assert registry.get_spec("openai") is None


def test_spec_bedrock_cache_definition(connexion_client):
    spec = registry.get_spec("bedrock-cache")
    assert spec.description == "AWS Login Cacheを使用し、トークンを自動更新する認証方式"
    assert spec.settings == {
        "apiKey": {"title": "認証情報（Login Cache）", "type": "password", "required": True},
    }
    assert spec.description_message_id == "000-44001"
    assert spec.setting_title_message_ids == {"apiKey": "000-44002"}
    assert spec.default_notes == "AWS Login Cache (automatic token refresh)"


def test_spec_bedrock_definition(connexion_client):
    spec = registry.get_spec("bedrock")
    assert spec.description == "手動登録したアクセスキー等の固定Credentialを使用する認証方式"
    assert list(spec.settings.keys()) == ["accessKeyId", "secretAccessKey", "sessionToken", "region"]
    assert spec.settings == {
        "accessKeyId": {"title": "AWS Access Key ID", "type": "text", "required": True},
        "secretAccessKey": {"title": "AWS Secret Access Key", "type": "password", "required": True},
        "sessionToken": {"title": "AWS Session Token (optional for SSO)", "type": "password", "required": False},
        "region": {"title": "AWS Region", "type": "text", "required": True},
    }
    assert spec.description_message_id == "000-44003"
    assert spec.setting_title_message_ids == {
        "accessKeyId": "000-44004",
        "secretAccessKey": "000-44005",
        "sessionToken": "000-44006",
        "region": "000-44007",
    }
    assert spec.default_notes is None


def test_spec_message_ids_cover_every_setting(connexion_client):
    """settingsの全項目に、タイトルの多言語IDが定義されている(定義漏れ防止)"""
    for spec in registry.list_specs():
        assert spec.description_message_id, spec.service_id
        assert set(spec.setting_title_message_ids) == set(spec.settings), spec.service_id


# ==================== 認証情報の入力チェック(登録・更新時) ====================

def test_validate_bedrock_cache_credential_data(connexion_client):
    """bedrock-cache: apiKeyにidTokenを含むJSON文字列が必要(400-25009)"""
    spec = registry.get_spec("bedrock-cache")

    assert spec.validate_credential_data({"apiKey": '{"idToken": "x", "region": "ap-northeast-1"}'}) is None

    for invalid in [{}, {"apiKey": ""}, {"apiKey": "not json"}, {"apiKey": "[]"}, {"apiKey": '{"accessToken": "x"}'}, {"apiKey": 123}]:
        error = spec.validate_credential_data(invalid)
        assert error is not None, invalid
        assert error.message_id == "400-25009", invalid
        assert "idToken" in error.default_message


def test_validate_bedrock_credential_data(connexion_client):
    """bedrock: regionが必須(400-25016)"""
    spec = registry.get_spec("bedrock")

    assert spec.validate_credential_data({"accessKeyId": "a", "secretAccessKey": "b", "region": "ap-northeast-1"}) is None

    for invalid in [{}, {"region": ""}, {"accessKeyId": "a", "secretAccessKey": "b"}]:
        error = spec.validate_credential_data(invalid)
        assert error is not None, invalid
        assert error.message_id == "400-25016", invalid
        assert "region" in error.default_message
