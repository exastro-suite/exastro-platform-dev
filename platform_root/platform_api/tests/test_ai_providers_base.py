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
services/ai_assistant/providers/base.py の単体テスト

base.pyは特定のAIサービスのライブラリやglobalsに依存しないため、テスト自体はHTTPリクエストやDBを使わない。
ただしtests/conftest.pyの自動実行fixture(data_initalize)がglobals.loggerを使うため、
globals.loggerの初期化のためだけに、各テストの引数にconnexion_clientを含める(他のテストファイルと同じ流儀)。
"""

import dataclasses

import pytest

from services.ai_assistant.providers.base import (
    AI_PROVIDER_ERROR_KINDS,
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
    ProviderSpec,
    Usage,
    VerifyResult,
)


# ==================== Usage ====================

def test_usage_total_tokens(connexion_client):
    """total_tokensはinput_tokensとoutput_tokensの合計(キャッシュ分は含めない)"""
    usage = Usage(input_tokens=10, output_tokens=5, cache_creation_input_tokens=100, cache_read_input_tokens=200)
    assert usage.total_tokens == 15


def test_usage_cache_tokens_default_zero(connexion_client):
    """キャッシュ関連のトークン数の既定値は0"""
    usage = Usage(input_tokens=1, output_tokens=2)
    assert usage.cache_creation_input_tokens == 0
    assert usage.cache_read_input_tokens == 0


# ==================== CompletionRequest ====================

def test_completion_request_defaults(connexion_client):
    """systemとtoolsの既定値はNone"""
    request = CompletionRequest(model_id="m", messages=[], max_tokens=10)
    assert request.system is None
    assert request.tools is None


def test_completion_request_is_frozen_and_replaceable(connexion_client):
    """リクエストは変更不可で、max_tokensの差し替えはdataclasses.replaceで行う"""
    request = CompletionRequest(model_id="m", messages=[{"role": "user"}], max_tokens=100)
    with pytest.raises(dataclasses.FrozenInstanceError):
        request.max_tokens = 50

    retried = dataclasses.replace(request, max_tokens=50)
    assert retried.max_tokens == 50
    assert request.max_tokens == 100
    assert retried.messages is request.messages


# ==================== CompletionResult ====================

def test_completion_result_fields(connexion_client):
    """応答のcontentブロック・stop_reason・usage・http_status・latency_msを保持する"""
    result = CompletionResult(
        content=[{"type": "tool_use", "id": "t1", "name": "n", "input": {}}],
        stop_reason="tool_use",
        usage=Usage(input_tokens=1, output_tokens=2),
        http_status=200,
        latency_ms=123,
    )
    assert result.content[0]["type"] == "tool_use"
    assert result.stop_reason == "tool_use"
    assert result.usage.total_tokens == 3
    assert result.http_status == 200
    assert result.latency_ms == 123


# ==================== ModelInfo / VerifyResult ====================

def test_model_info_to_dict(connexion_client):
    """to_dictはモデル一覧APIの要素と同じキーを返す"""
    info = ModelInfo(id="i", name="n", description="d", type="SYSTEM_DEFINED", status="ACTIVE", models=[{"modelArn": "a"}])
    assert info.to_dict() == {
        "id": "i",
        "name": "n",
        "description": "d",
        "type": "SYSTEM_DEFINED",
        "status": "ACTIVE",
        "models": [{"modelArn": "a"}],
    }
    assert list(info.to_dict().keys()) == ["id", "name", "description", "type", "status", "models"]


def test_verify_result_to_dict_with_details(connexion_client):
    """to_dictはvalid/messageに加えて付加情報を同じ階層に展開する"""
    result = VerifyResult(valid=True, message="ok", details={"account_id": "123", "user_id": "u", "arn": "a"})
    assert result.to_dict() == {"valid": True, "message": "ok", "account_id": "123", "user_id": "u", "arn": "a"}


def test_verify_result_to_dict_without_details(connexion_client):
    """付加情報が無ければvalid/messageのみ"""
    assert VerifyResult(valid=False, message="ng").to_dict() == {"valid": False, "message": "ng"}


# ==================== AiProviderError ====================

def test_ai_provider_error_kinds(connexion_client):
    """kindはupstream/max_tokens_exceeded/timeout/connectionの4種"""
    assert AI_PROVIDER_ERROR_KINDS == {"upstream", "max_tokens_exceeded", "timeout", "connection"}
    assert {KIND_UPSTREAM, KIND_MAX_TOKENS_EXCEEDED, KIND_TIMEOUT, KIND_CONNECTION} == AI_PROVIDER_ERROR_KINDS


def test_ai_provider_error_attributes(connexion_client):
    """上流のHTTPステータス・エラーコード・max_tokens上限値を保持する"""
    error = AiProviderError(
        KIND_MAX_TOKENS_EXCEEDED,
        "exceeds the model limit of 128000.",
        http_status=400,
        code="ValidationException",
        max_tokens_limit=128000,
    )
    assert error.kind == "max_tokens_exceeded"
    assert error.message == "exceeds the model limit of 128000."
    assert str(error) == "exceeds the model limit of 128000."
    assert error.http_status == 400
    assert error.code == "ValidationException"
    assert error.max_tokens_limit == 128000


def test_ai_provider_error_defaults_to_none(connexion_client):
    """HTTPステータスが得られないエラー(タイムアウト等)では、http_status/code/max_tokens_limitはNone"""
    error = AiProviderError(KIND_TIMEOUT, "Read timeout")
    assert error.http_status is None
    assert error.code is None
    assert error.max_tokens_limit is None


def test_ai_provider_error_unknown_kind_rejected(connexion_client):
    """未定義のkindは受け付けない"""
    with pytest.raises(ValueError):
        AiProviderError("unknown", "msg")


# ==================== AiProvider ====================

class _DummyProvider(AiProvider):
    service_id = "dummy"

    def complete(self, request):
        return CompletionResult(
            content=[], stop_reason="end_turn", usage=Usage(0, 0), http_status=200, latency_ms=0
        )

    def list_models(self):
        return []

    def verify(self):
        return VerifyResult(valid=True, message="ok")


def test_ai_provider_is_abstract(connexion_client):
    """抽象メソッドを実装していないクラスはインスタンス化できない"""
    class _Incomplete(AiProvider):
        service_id = "incomplete"

    with pytest.raises(TypeError):
        _Incomplete()


def test_ai_provider_refreshed_credential_data_default_none(connexion_client):
    """更新された認証情報の既定値はNone(bedrock-cache以外は常にNone)"""
    provider = _DummyProvider()
    assert provider.service_id == "dummy"
    assert provider.refreshed_credential_data() is None


# ==================== ProviderSpec ====================

def test_provider_spec_creates_provider_and_validates(connexion_client):
    """factoryでプロバイダーを生成でき、validate_credential_dataでサービス固有のチェックができる"""
    def _validate(credential_data):
        if not credential_data.get("region"):
            return CredentialValidationError(message_id="400-25016", default_message="region is required")
        return None

    spec = ProviderSpec(
        service_id="dummy",
        name="Dummy",
        description="dummy service",
        settings={"region": {"title": "Region", "type": "text", "required": True}},
        factory=lambda credential_data: _DummyProvider(),
        validate_credential_data=_validate,
    )

    assert isinstance(spec.factory({}), _DummyProvider)
    assert spec.validate_credential_data({"region": "ap-northeast-1"}) is None
    error = spec.validate_credential_data({})
    assert error.message_id == "400-25016"
    assert spec.description_message_id is None
    assert spec.setting_title_message_ids == {}
    assert spec.default_notes is None
