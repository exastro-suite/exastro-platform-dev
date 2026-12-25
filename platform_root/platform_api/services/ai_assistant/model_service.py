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
Model Service

AIサービスの使用可能なモデル一覧を取得

モデル一覧の取得そのものは、AIサービスごとのプロバイダー(services/ai_assistant/providers)が行う。
このサービスは、Credentialの取得・プロバイダーの生成・最終使用日時と更新された認証情報の書き戻しを担う。
"""

from typing import List, Dict

from common_library.common import common
from services.users.ai_credential_service import (
    get_ai_credential_service,
    CredentialNotFound,
)
from services.ai_assistant.providers import registry
from services.ai_assistant.providers.base import (
    AiProviderError,
    KIND_TIMEOUT,
)

import globals


class ModelService:
    """
    Model Service

    AIサービスの使用可能なモデル一覧を取得
    """

    def get_bedrock_models(
        self,
        organization_id: str,
        user_id: str,
        credential_type: str,
    ) -> List[Dict]:
        """
        Bedrockの使用可能なモデル一覧を取得

        Args:
            organization_id: Organization ID
            user_id: User ID
            credential_type: Credentialタイプ (bedrock-cache または bedrock)

        Returns:
            モデル一覧
        """
        try:
            credential_service = get_ai_credential_service()
            credential = credential_service.get_active_credential(
                organization_id=organization_id,
                user_id=user_id,
                credential_type=credential_type,
            )

            provider = registry.create_provider(credential_type, credential.credential_data)
            model_list = [model.to_dict() for model in provider.list_models()]

            globals.logger.debug(
                f"Retrieved {len(model_list)} Bedrock models for "
                f"service={credential_type}, org={organization_id}, user={user_id}"
            )

            # 最終使用日時の更新（AIサービス呼び出し後）
            # bedrock-cacheの場合、トークンが自動更新されている可能性があるため、更新後の認証情報も一緒に保存する
            # (bedrock(固定トークン)の場合は、LAST_USED_ATのみ更新)
            refreshed_credential_data = provider.refreshed_credential_data()
            if refreshed_credential_data:
                credential_service.update_last_used(
                    organization_id=organization_id,
                    credential_id=credential.credential_id,
                    credential_data=refreshed_credential_data,
                )
            else:
                credential_service.update_last_used(
                    organization_id=organization_id,
                    credential_id=credential.credential_id
                )

            return model_list

        except AiProviderError as e:
            if e.kind == KIND_TIMEOUT:
                # タイムアウト → InternalError
                globals.logger.error(f"Bedrock request timeout: {e.message}")
                message_id = "500-46001"
                message = f"モデル一覧取得がタイムアウトしました: {e.message}"
                raise common.InternalErrorException(
                    message_id=message_id, message=message
                ) from e
            raise

        except CredentialNotFound as e:
            globals.logger.error(f"Credential not found: {e}")
            raise

        except Exception as e:
            globals.logger.error(f"Failed to get Bedrock models: {e}", exc_info=True)
            raise


# シングルトンインスタンス
_service_instance = None


def get_model_service() -> ModelService:
    """
    Model Serviceのシングルトンインスタンスを取得

    Returns:
        ModelService
    """
    global _service_instance
    if _service_instance is None:
        _service_instance = ModelService()
    return _service_instance
