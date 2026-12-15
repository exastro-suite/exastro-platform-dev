#   Copyright 2027 NEC Corporation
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

from flask import request
import connexion
from contextlib import closing
import json
import inspect


from common_library.common import common, validation, multi_lang, maintenancemode
from common_library.common import api_ita_admin_call, check_authority
from common_library.common.db import DBconnector
from libs import queries_workspaces

import globals



@common.platform_exception_handler
def sync_workspace_create(body, organization_id):
    """ワークスペース間同期のキュー登録 Register a sync between workspaces

    :param body:
    :type body: dict | bytes
    :param organization_id:
    :type organization_id: str

    :rtype: InlineResponse202
    """
    globals.logger.info(f"### func:{inspect.currentframe().f_code.co_name}")

    r = connexion.request

    user_id = r.headers.get("User-id")
    encode_roles = r.headers.get("Roles")
    language = r.headers.get("Language")

    body = r.get_json()
    from_workspace_id = body.get("from_workspace_id") if isinstance(body, dict) else None
    to_workspace_id = body.get("to_workspace_id") if isinstance(body, dict) else None

    # メンテナンスモード(data_update_stop)中は、エラー
    # error during maintenance mode (data_update_stop)
    mode_name = "data_update_stop"
    maintenance_mode = maintenancemode.maintenace_mode_get(mode_name)
    if maintenance_mode == "1":
        message_id = f"498-47001"
        message = multi_lang.get_text(
            message_id,
            "メンテナンス中の為、同期は利用出来ません。({}:{})",
            from_workspace_id,
            to_workspace_id)
        raise common.MaintenanceException(message_id=message_id, message=message)

    # validation check
    validate = validation.validate_workspace_id(from_workspace_id)
    if not validate.ok:
        return common.response_validation_error(validate)
    validate = validation.validate_workspace_id(to_workspace_id)
    if not validate.ok:
        return common.response_validation_error(validate)

    # 同期元と同期先に同じワークスペースは指定できない
    # The same workspace cannot be specified as the sync source and the sync destination
    if from_workspace_id == to_workspace_id:
        message_id = f"400-47001"
        message = multi_lang.get_text(
            message_id,
            "同期元と同期先に同じワークスペースは指定できません。({})",
            from_workspace_id)
        raise common.BadRequestException(message_id=message_id, message=message)

    # ワークスペースの存在チェック(ワークスペースを削除した場合はレコードが削除されるため、存在しない=廃止済みを含む)
    # Workspace existence check (a deleted workspace has no record)
    __check_workspaces_exist(organization_id, [from_workspace_id, to_workspace_id])

    # ita-api-adminの呼び出し(T_WORKSPACE_SYNC_LOGへの登録)
    # Call ita-api-admin (register to T_WORKSPACE_SYNC_LOG)
    response = api_ita_admin_call.ita_sync_workspace_create(organization_id, body, user_id, encode_roles, language)

    if response.status_code != 202:
        globals.logger.error(f"response.status_code:{response.status_code}")
        globals.logger.error(f"response.text:{response.text}")
        try:
            return_json = json.loads(response.text)
        except Exception:
            return_json = {}
        raise common.CallException(
            status_code=response.status_code,
            data=return_json.get("data"),
            message_id=return_json.get("result"),
            message=return_json.get("message"),
        )

    return_json = json.loads(response.text)

    return common.response_status(202, return_json.get("data"), "000-00000", "SUCCESS")


def __check_workspaces_exist(organization_id, workspace_ids):
    """ワークスペースの存在チェック Workspace existence check

    Args:
        organization_id (str): organization id
        workspace_ids (list): workspace ids

    Raises:
        common.BadRequestException: 存在しないワークスペースが含まれる場合
    """
    with closing(DBconnector().connect_orgdb(organization_id)) as conn:
        with conn.cursor() as cursor:
            parameter = {f"workspace_id_{i}": workspace_id for i, workspace_id in enumerate(workspace_ids)}
            placeholders = ", ".join([f"%({key})s" for key in parameter.keys()])
            str_where = f" WHERE workspace_id IN ({placeholders})"
            cursor.execute(queries_workspaces.SQL_QUERY_WORKSPACES + str_where, parameter)
            result = cursor.fetchall()

    exist_ids = [row["WORKSPACE_ID"] for row in result]
    not_exist_ids = [workspace_id for workspace_id in workspace_ids if workspace_id not in exist_ids]
    if len(not_exist_ids) > 0:
        message_id = f"400-47002"
        message = multi_lang.get_text(
            message_id,
            "指定されたワークスペースが存在しません。({})",
            ",".join(not_exist_ids))
        raise common.BadRequestException(message_id=message_id, message=message)


@common.platform_exception_handler
def sync_workspace_list(
    organization_id, sync_id=None, status=None, from_workspace_id=None, to_workspace_id=None, workspace_id=None,
    execution_no=None, execution_user=None, register_timestamp_from=None, register_timestamp_to=None
):
    """ワークスペース間の同期履歴の一覧を取得する List returns list of syncs between workspaces

    クエリパラメータが指定された場合は、すべての条件に一致するものだけを返す
    If query parameters are specified, only those that match all the conditions are returned

    :param organization_id:
    :type organization_id: str
    :param sync_id: ワークスペース間の同期履歴のID(完全一致)
    :type sync_id: str
    :param status: ステータス(完全一致)
    :type status: str
    :param from_workspace_id: 同期元のワークスペースID(完全一致)
    :type from_workspace_id: str
    :param to_workspace_id: 同期先のワークスペースID(完全一致)
    :type to_workspace_id: str
    :param workspace_id: ワークスペースID(同期元または同期先が一致)
    :type workspace_id: str
    :param execution_no: 実行No(エクスポートまたはインポートの実行Noが一致)
    :type execution_no: str
    :param execution_user: 登録したユーザー(完全一致)
    :type execution_user: str
    :param register_timestamp_from: 登録日時の範囲(開始。この日時を含む。ISO 8601形式)
    :type register_timestamp_from: str
    :param register_timestamp_to: 登録日時の範囲(終了。この日時を含む。ISO 8601形式)
    :type register_timestamp_to: str

    :rtype: SyncWorkspaceList
    """
    globals.logger.info(f"### func:{inspect.currentframe().f_code.co_name}")

    r = connexion.request

    user_id = r.headers.get("User-id")
    encode_roles = r.headers.get("Roles")
    language = r.headers.get("Language")

    # 検索条件(未指定のパラメータは対象外)
    search_params = {
        "sync_id": sync_id,
        "status": status,
        "from_workspace_id": from_workspace_id,
        "to_workspace_id": to_workspace_id,
        "workspace_id": workspace_id,
        "execution_no": execution_no,
        "execution_user": execution_user,
        "register_timestamp_from": register_timestamp_from,
        "register_timestamp_to": register_timestamp_to,
    }
    search_params = {key: value for key, value in search_params.items() if value is not None}

    response = api_ita_admin_call.ita_sync_workspace_list(organization_id, search_params, user_id, encode_roles, language)

    return __response_from_ita_admin(response)


@common.platform_exception_handler
def sync_workspace_journal(organization_id, sync_id):
    """ワークスペース間の同期履歴の変更履歴を、IDを指定して取得する Journal returns journal of a sync between workspaces

    :param organization_id:
    :type organization_id: str
    :param sync_id:
    :type sync_id: str

    :rtype: SyncWorkspaceJournalList
    """
    globals.logger.info(f"### func:{inspect.currentframe().f_code.co_name}")

    r = connexion.request

    user_id = r.headers.get("User-id")
    encode_roles = r.headers.get("Roles")
    language = r.headers.get("Language")

    response = api_ita_admin_call.ita_sync_workspace_journal(organization_id, sync_id, user_id, encode_roles, language)

    return __response_from_ita_admin(response)


def __response_from_ita_admin(response):
    """ita-api-adminのレスポンスを返却する(200以外は、エラーとしてそのまま返却する)
       Return the response of ita-api-admin (return as an error except for 200)

    Args:
        response (Response): ita-api-adminのレスポンス

    Returns:
        response: HTTP Response
    """
    if response.status_code != 200:
        globals.logger.error(f"response.status_code:{response.status_code}")
        globals.logger.error(f"response.text:{response.text}")
        try:
            return_json = json.loads(response.text)
        except Exception:
            return_json = {}
        raise common.CallException(
            status_code=response.status_code,
            data=return_json.get("data"),
            message_id=return_json.get("result"),
            message=return_json.get("message"),
        )

    return common.response_200_ok(json.loads(response.text).get("data"))
