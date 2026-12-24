#   Copyright 2023 NEC Corporation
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

from contextlib import closing
import json
import ulid
from datetime import datetime

from common_library.common import common, validation, const
from common_library.common.db import DBconnector
from common_library.common import encrypt
from common_library.common import multi_lang
from common_library.common.libs import queries_bl_notification
from common_library.common import api_ita_admin_call
from common_library.common import organization_options

import globals


def settings_destination_get(organization_id, workspace_id, destination_id):  # noqa: E501
    """List returns list of settings notifications

    Args:
        organization_id (str): organization_id
        workspace_id (str): workspace_id
        destination_id (str): destination_id

    Returns:
        Response: http response
    """

    # destination_id list get
    with closing(DBconnector().connect_workspacedb(organization_id, workspace_id)) as conn:
        with conn.cursor() as cursor:
            if destination_id:
                str_where = " WHERE destination_id = %(destination_id)s"
                parameter = {
                    "destination_id": destination_id,
                }
            else:
                str_where = ""
                parameter = {}

            cursor.execute(queries_bl_notification.SQL_QUERY_NOTIFICATION_DESTINATION + str_where, parameter)
            result = cursor.fetchone()

    # 取得した結果が存在しない場合は、何もしない
    # If the obtained result does not exist, do nothing
    if result is not None:
        globals.logger.debug(f"result:{result}")
        data = settings_notification_rowset(result)

        # ServiceNowの場合は、servicenow_passwordを返却値から削除する
        if data["kind"] == const.DESTINATION_KIND_SERVICENOW:
            del data["destination_informations"][0]["servicenow_password"]

        return data
    else:
        raise common.NotFoundException(
            message_id="404-35001",
            message=multi_lang.get_text("404-35001", "通知先情報が存在しません(id:{0})", destination_id)
        )


def settings_notification_rowset(row):
    row_set = {
        "id": row["DESTINATION_ID"],
        "name": row["DESTINATION_NAME"],
        "kind": row["DESTINATION_KIND"],
        "conditions": json.loads(row["CONDITIONS"]),
        "destination_informations": json.loads(encrypt.decrypt_str(row["DESTINATION_INFORMATIONS"])),
        "enable_batch": True if row["ENABLE_BATCH"] == 1 else False,
        "batch_period_seconds": row["BATCH_PERIOD_SECONDS"],
        "batch_count_limit": row["BATCH_COUNT_LIMIT"],
        "create_timestamp": common.datetime_to_str(row["CREATE_TIMESTAMP"]),
        "create_user": row["CREATE_USER"],
        "last_update_timestamp": common.datetime_to_str(row["LAST_UPDATE_TIMESTAMP"]),
        "last_update_user": row["LAST_UPDATE_USER"],
    }

    return row_set


def settings_notification_list(organization_id, workspace_id, event_type_true=None, event_type_false=None):  # noqa: E501
    """List returns list of settings notifications

    Args:
        organization_id (str): organization_id
        workspace_id (str): workspace_id
        event_type_true (str): event_type true item_name (delimit ,)
        event_type_false (str): event_type false item_name (delimit ,)

    Returns:
        Response: http response
    """

    WhereArray = []
    # event_type Trueの抽出SQL作成
    # Create extraction SQL for event_type True
    if event_type_true:
        for cond in event_type_true:
            cond = common.rep_sql_json_para(cond)
            WhereArray.append(f" AND JSON_EXTRACT(CONDITIONS, '$.{cond}') = True")
    # event_type Falseの抽出SQL作成
    # Create extraction SQL for event_type False
    if event_type_false:
        for cond in event_type_false:
            cond = common.rep_sql_json_para(cond)
            WhereArray.append(f" AND JSON_EXTRACT(CONDITIONS, '$.{cond}') = False")

    # 条件結合
    # conditional join
    if len(WhereArray) > 0:
        Where = ' WHERE' + ''.join(WhereArray)[4:]
    else:
        Where = ''

    globals.logger.debug(f"Where:{Where}")

    # destination_id list get
    with closing(DBconnector().connect_workspacedb(organization_id, workspace_id)) as conn:
        with conn.cursor() as cursor:
            cursor.execute(queries_bl_notification.SQL_QUERY_NOTIFICATION_DESTINATION + Where)
            result = cursor.fetchall()

    data = []
    for row in result:
        data.append(settings_notification_rowset(row))

    return data


def validate_notification_register(body):  # noqa: E501
    """ register message notifications validate check

    Args:
        body (dict): json

    Returns:
        Response: validate response
    """

    # validation check
    validate = validation.validate_notifications(body)
    if not validate.ok:
        return validate

    for row in body:
        validate = validation.validate_destination_id(row.get('destination_id'))
        if not validate.ok:
            return validate
        validate = validation.validate_func_id(row.get('func_id'))
        if not validate.ok:
            return validate
        globals.logger.debug("func_informations:{0}".format(row.get('func_informations')))
        validate = validation.validate_func_informations(row.get('func_informations'))
        if not validate.ok:
            return validate
        validate = validation.validate_notification_message(row.get('message'))
        if not validate.ok:
            return validate

    return validation.result(True)


def notification_register(body, organization_id, workspace_id, user_id):  # noqa: E501
    """Register for message notifications

    Args:
        body (dict): json
        organization_id (str): organization_id
        workspace_id (str): workspace_id
        user_id (str): user_id

    Returns:
        Response: http response
    """

    insert_notifications = []
    data = []
    with closing(DBconnector().connect_workspacedb(organization_id, workspace_id)) as conn:
        with conn.cursor() as cursor:
            for row in body:
                destination_id = row.get('destination_id')
                # destination_idの存在チェック
                # exists check to destination_id
                cursor.execute(
                    queries_bl_notification.SQL_QUERY_NOTIFICATION_DESTINATION + " WHERE destination_id = %(destination_id)s",
                    {"destination_id": destination_id}
                )

                destinations = cursor.fetchall()
                if len(destinations) == 0:
                    raise common.NotFoundException(
                        message_id="404-35001",
                        message=multi_lang.get_text("404-35001", "通知先情報が存在しません(id:{0})", destination_id)
                    )
                destination = destinations[0]

                insert_notifications.append({
                    "notification_id": ulid.new().str,
                    "destination_id": destination.get('DESTINATION_ID'),
                    "destination_name": destination.get('DESTINATION_NAME'),
                    "destination_kind": destination.get('DESTINATION_KIND'),
                    "destination_informations": destination.get('DESTINATION_INFORMATIONS'),
                    "conditions": destination.get('CONDITIONS'),
                    "func_id": row.get('func_id'),
                    "func_informations": json.dumps(row.get('func_informations')),
                    "message_informations": json.dumps(row.get('message')),
                    "notification_status": const.NOTIFICATION_STATUS_UNSENT,
                    "notification_timestamp": None,
                    "create_user": user_id,
                    "last_update_user": user_id,
                    "enable_batch": destination.get('ENABLE_BATCH'),
                    "batch_period_seconds": destination.get('BATCH_PERIOD_SECONDS'),
                    "batch_count_limit": destination.get('BATCH_COUNT_LIMIT'),
                    "enable_retry": destination.get('ENABLE_RETRY'),
                    "retry_count_limit": destination.get('RETRY_COUNT_LIMIT'),
                    "retry_count": 0 if destination.get('ENABLE_RETRY') else None,
                })

    with closing(DBconnector().connect_workspacedb(organization_id, workspace_id)) as conn:
        with conn.cursor() as cursor:
            for parameter in insert_notifications:
                try:
                    try:
                        cursor.execute(queries_bl_notification.SQL_INSERT_NOTIFICATION_MESSAGE, parameter)

                    except Exception as e:
                        globals.logger.error(f"exception:{e.args}")
                        message_id = "500-35003"
                        message = multi_lang.get_text(
                            message_id,
                            "メッセージ通知の登録に失敗しました(destination id:{0})",
                            parameter['destination_id'],
                        )
                        raise common.InternalErrorException(message_id=message_id, message=message)

                except Exception:
                    conn.rollback()
                    raise

                data.append(parameter['notification_id'])

            conn.commit()

    with closing(DBconnector().connect_platformdb()) as conn:
        with conn.cursor() as cursor:
            for notifications_row in insert_notifications:

                if notifications_row.get('enable_batch'):
                    # 通知先IDと通知先の更新日時でbatch送信のグループ化する（更新日時は通知先の情報が変わってるかもしれないので、グループ化しないようにする対処）
                    # Group batch sending by destination ID and destination update date and time (the destination information may have changed at the update date, so grouping is not performed)
                    batch_group_key = json.dumps({
                        "destination_id": destination.get("DESTINATION_ID"),
                        "last_update_timestamp": int(destination.get("LAST_UPDATE_TIMESTAMP", datetime.min).timestamp())
                    })
                else:
                    batch_group_key = None

                parameter = {
                    "process_id": ulid.new().str,
                    "process_kind": const.PROCESS_KIND_NOTIFICATION,
                    "process_exec_id": notifications_row.get("notification_id"),
                    "organization_id": organization_id,
                    "workspace_id": workspace_id,
                    "enable_batch": notifications_row.get('enable_batch'),
                    "batch_period_seconds": notifications_row.get('batch_period_seconds'),
                    "batch_count_limit": notifications_row.get('batch_count_limit'),
                    "batch_group_key": batch_group_key,
                    "last_update_user": user_id,
                }
                try:
                    try:
                        cursor.execute(queries_bl_notification.SQL_INSERT_PROCESS_QUEUE_BATCH, parameter)

                        # QUEUEは1件ずつコミット
                        # QUEUE commits one item at a time
                        conn.commit()

                    except Exception as e:
                        globals.logger.error(f"exception:{e.args}")
                        message_id = "500-35003"
                        message = multi_lang.get_text(
                            message_id,
                            "処理キューの登録に失敗しました(process id:{0})",
                            parameter['process_id'],
                        )
                        raise common.InternalErrorException(message_id=message_id, message=message)

                except Exception:
                    conn.rollback()
                    raise

    return data


def notification_list(organization_id, workspace_id, page_size=None, current_page=None, details_info=None, func_id=None, match=None, like_before=None, like_after=None, like_all=None):  # noqa: E501
    """
    """

    WhereArray = []
    values = {}
    # event_type Trueの抽出SQL作成
    # Create extraction SQL for event_type True
    if match:
        col = True
        colName = ""
        for cond in match:
            if col:
                colName = common.rep_sql_json_para(cond)
                col ^= True
            else:
                values.update({f"values{len(values)+1}": common.rep_sql_json_para(cond)})
                WhereArray.append(f" AND JSON_EXTRACT(CONDITIONS, '$.{colName}') = %(values{len(values)})s")
                col ^= True
    if like_before:
        col = True
        colName = ""
        for cond in like_before:
            if col:
                colName = common.rep_sql_json_para(cond)
                col ^= True
            else:
                values.update({f"values{len(values)+1}": "%" + common.rep_sql_json_para(cond)})
                WhereArray.append(f" AND JSON_EXTRACT(CONDITIONS, '$.{colName}') LIKE %(values{len(values)})s")
                col ^= True
    if like_after:
        col = True
        colName = ""
        for cond in like_after:
            if col:
                colName = common.rep_sql_json_para(cond)
                col ^= True
            else:
                values.update({f"values{len(values)+1}": common.rep_sql_json_para(cond) + "%"})
                WhereArray.append(f" AND JSON_EXTRACT(CONDITIONS, '$.{colName}') LIKE %(values{len(values)})s")
                col ^= True
    if like_all:
        col = True
        colName = ""
        for cond in like_all:
            if col:
                colName = common.rep_sql_json_para(cond)
                col ^= True
            else:
                values.update({f"values{len(values)+1}": "%" + common.rep_sql_json_para(cond) + "%"})
                WhereArray.append(f" AND JSON_EXTRACT(CONDITIONS, '$.{colName}') LIKE %(values{len(values)})s")
                col ^= True
    # 条件結合
    # conditional join
    if len(WhereArray) > 0:
        Where = ' WHERE' + ''.join(WhereArray)[4:]
    else:
        Where = ''

    globals.logger.debug(f"Where:{Where}")
    globals.logger.debug(f"values:{values}")

    """ ↓試験用のロジック"""
    # destination_id list get
    with closing(DBconnector().connect_workspacedb(organization_id, workspace_id)) as conn:
        with conn.cursor() as cursor:
            cursor.execute(queries_bl_notification.SQL_QUERY_NOTIFICATION_DESTINATION + Where, values)
            result = cursor.fetchall()
    data = []
    for row in result:
        # 該当のロールがある場合のみ、設定
        # Set only if there is a corresponding role
        # if row["DESTINATION_ID"] in posible_destination_id or posible_all_workspace:
        row = {
            "id": row["DESTINATION_ID"],
            "name": row["DESTINATION_NAME"],
            "kind": row["DESTINATION_KIND"],
            "conditions": json.loads(row["CONDITIONS"]),
            "destination_informations": json.loads(encrypt.decrypt_str(row["DESTINATION_INFORMATIONS"])),
            "create_timestamp": common.datetime_to_str(row["CREATE_TIMESTAMP"]),
            "create_user": row["CREATE_USER"],
            "last_update_timestamp": common.datetime_to_str(row["LAST_UPDATE_TIMESTAMP"]),
            "last_update_user": row["LAST_UPDATE_USER"],
        }
        data.append(row)
    """ ↑試験用のロジック """

    return data


def settings_notification_delete(organization_id, workspace_id, destination_id, user_id, roles, language):
    """Delete a notification destination

    Args:
        organization_id (str): organization_id
        workspace_id (str): workspace_id
        destination_id (str): destination_id
        user_id (str): user_id
        roles (str): roles
        language (str): language
    """

    if organization_options.is_enabled_options_ita_drivers(organization_id, "oase"):
        # OASEが有効の場合、通知先で使用されているかチェックする

        # ITAに通知先IDを利用しているか問い合わせる
        # 通知先として利用されている場合は削除不可とするため、エラーを返す
        check_target = {
            "rule": [
                "before_notification_destination",
                "after_notification_destination"
            ]
        }

        check_id_list = []
        for key, value in check_target.items():
            for item in value:
                r_ita_notification_destination = api_ita_admin_call.ita_notification_destination(
                    organization_id, workspace_id, key, item, user_id, roles, language)

                if r_ita_notification_destination.status_code != 200:
                    message_id = "500-35002"
                    message = multi_lang.get_text(message_id, "利用中の通知先の取得に失敗しました(menu:{0} column:{1})", key, item)
                    raise common.InternalErrorException(message_id=message_id, message=message)

                result_dict = r_ita_notification_destination.json()
                check_id_list.extend(json.loads(result_dict.get("data")))

        #  重複を排除する
        check_id_list = list(set(check_id_list))

        if destination_id in check_id_list:
            message_id = "400-35001"
            message = multi_lang.get_text(message_id, "指定された通知先は利用されているため削除できません(destination id:{0})", destination_id)
            raise common.BadRequestException(message_id=message_id, message=message)

    with closing(DBconnector().connect_workspacedb(organization_id, workspace_id)) as conn:
        with conn.cursor() as cursor:
            try:
                cursor.execute(queries_bl_notification.SQL_DELETE_NOTIFICATION_DESTINATION, {"destination_id": destination_id})
                conn.commit()
            except Exception as e:
                globals.logger.error(f"exception:{e.args}")
                message_id = "500-35001"
                message = multi_lang.get_text(
                    message_id,
                    "通知先の削除に失敗しました(destination id:{0})",
                    destination_id
                )
                raise common.InternalErrorException(message_id=message_id, message=message)

    return None


def notification_job_get(organization_id, workspace_id, notification_id):
    """Get notification job by ID

    Args:
        organization_id (str): organization_id
        workspace_id (str): workspace_id
        notification_id (str): notification_id

    Returns:
        dict: notification job record
    """
    with closing(DBconnector().connect_workspacedb(organization_id, workspace_id)) as conn:
        with conn.cursor() as cursor:
            cursor.execute(queries_bl_notification.SQL_QUERY_NOTIFICATION_MESSAGE_BY_ID, {"notification_id": notification_id})
            result = cursor.fetchone()

    if result is None:
        raise common.NotFoundException(
            message_id="404-35002",
            message=multi_lang.get_text("404-35002", "通知ジョブが存在しません(notification_id:{0})", notification_id)
        )

    data = notification_job_rowset(result)
    return data


#   並び替え可能な項目とDBカラム名の対応(SQLインジェクション対策のため許可リストを介して解決する)
#   Sortable fields mapped to DB columns (resolved through an allow-list to prevent SQL injection)
NOTIFICATION_JOB_SORT_COLUMNS = {
    "id": "NOTIFICATION_ID",
    "destination_name": "DESTINATION_NAME",
    "destination_kind": "DESTINATION_KIND",
    "notification_status": "NOTIFICATION_STATUS",
    "create_timestamp": "CREATE_TIMESTAMP",
    "notification_timestamp": "NOTIFICATION_TIMESTAMP",
    "last_update_timestamp": "LAST_UPDATE_TIMESTAMP",
    "http_response_code": "HTTP_RESPONSE_CODE",
    "retry_count": "RETRY_COUNT",
}


def _escape_like(value):
    """LIKE検索用にワイルドカード文字(\\, %, _)をエスケープする

    Args:
        value (str): エスケープ対象の値

    Returns:
        str: エスケープ後の値（呼び出し側でLIKE句に`ESCAPE '\\\\'`の指定が必要）
    """
    return value.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')


def notification_job_list(organization_id, workspace_id, page_size=100, current_page=1,
                          id=None, notification_status=None, func_id=None, destination_id=None,
                          destination_name=None, destination_kind=None,
                          http_response_code=None, http_response_body=None, retry_count=None,
                          from_date=None, to_date=None,
                          notification_from_date=None, notification_to_date=None,
                          last_update_from_date=None, last_update_to_date=None,
                          sort_key='create_timestamp', sort_order='desc'):
    """Get notification job list

    Args:
        organization_id (str): organization_id
        workspace_id (str): workspace_id
        page_size (int): records per page (default: 100)
        current_page (int): current page number (default: 1)
        id (str): filter by notification ID
        notification_status (str): filter by notification status
        func_id (str): filter by function ID
        destination_id (str): filter by destination ID
        destination_name (str): filter by destination name (partial match)
        destination_kind (str): filter by destination kind
        http_response_code (int): filter by HTTP response code
        http_response_body (str): filter by HTTP response body (partial match)
        retry_count (int): filter by retry count
        from_date (str): filter by create timestamp range (from)
        to_date (str): filter by create timestamp range (to)
        notification_from_date (str): filter by notification timestamp range (from)
        notification_to_date (str): filter by notification timestamp range (to)
        last_update_from_date (str): filter by last update timestamp range (from)
        last_update_to_date (str): filter by last update timestamp range (to)
        sort_key (str): field to sort by (default: create_timestamp)
        sort_order (str): sort order, "asc" or "desc" (default: desc)

    Returns:
        dict: list of notification job records with pagination info
    """
    # Build WHERE clause based on filters
    where_clauses = []
    parameters = {}

    if id:
        where_clauses.append("NOTIFICATION_ID = %(id)s")
        parameters["id"] = id

    if notification_status:
        where_clauses.append("NOTIFICATION_STATUS = %(notification_status)s")
        parameters["notification_status"] = notification_status

    if func_id:
        where_clauses.append("FUNC_ID = %(func_id)s")
        parameters["func_id"] = func_id

    if destination_id:
        where_clauses.append("DESTINATION_ID = %(destination_id)s")
        parameters["destination_id"] = destination_id

    if destination_name:
        where_clauses.append("DESTINATION_NAME LIKE %(destination_name)s ESCAPE '\\\\'")
        parameters["destination_name"] = f"%{_escape_like(destination_name)}%"

    if destination_kind:
        where_clauses.append("DESTINATION_KIND = %(destination_kind)s")
        parameters["destination_kind"] = destination_kind

    if http_response_code is not None:
        where_clauses.append("HTTP_RESPONSE_CODE = %(http_response_code)s")
        parameters["http_response_code"] = http_response_code

    if http_response_body:
        where_clauses.append("HTTP_RESPONSE_BODY LIKE %(http_response_body)s ESCAPE '\\\\'")
        parameters["http_response_body"] = f"%{_escape_like(http_response_body)}%"

    if retry_count is not None:
        where_clauses.append("RETRY_COUNT = %(retry_count)s")
        parameters["retry_count"] = retry_count

    if from_date:
        where_clauses.append("CREATE_TIMESTAMP >= %(from_date)s")
        parameters["from_date"] = from_date

    if to_date:
        where_clauses.append("CREATE_TIMESTAMP <= %(to_date)s")
        parameters["to_date"] = to_date

    if notification_from_date:
        where_clauses.append("NOTIFICATION_TIMESTAMP >= %(notification_from_date)s")
        parameters["notification_from_date"] = notification_from_date

    if notification_to_date:
        where_clauses.append("NOTIFICATION_TIMESTAMP <= %(notification_to_date)s")
        parameters["notification_to_date"] = notification_to_date

    if last_update_from_date:
        where_clauses.append("LAST_UPDATE_TIMESTAMP >= %(last_update_from_date)s")
        parameters["last_update_from_date"] = last_update_from_date

    if last_update_to_date:
        where_clauses.append("LAST_UPDATE_TIMESTAMP <= %(last_update_to_date)s")
        parameters["last_update_to_date"] = last_update_to_date

    where_clause = " WHERE " + " AND ".join(where_clauses) if where_clauses else ""

    # ソート項目・順序は許可リストに無い場合はデフォルトへフォールバックする
    sort_column = NOTIFICATION_JOB_SORT_COLUMNS.get(sort_key, NOTIFICATION_JOB_SORT_COLUMNS["create_timestamp"])
    sort_direction = "ASC" if str(sort_order).lower() == "asc" else "DESC"

    # page_sizeが100以上の場合、100で固定する。
    if page_size > 100:
        page_size = 100

    with closing(DBconnector().connect_workspacedb(organization_id, workspace_id)) as conn:
        with conn.cursor() as cursor:
            # Get total count
            count_query = queries_bl_notification.SQL_QUERY_NOTIFICATION_MESSAGES_COUNT + where_clause
            cursor.execute(count_query, parameters)
            total = cursor.fetchone()["count"]

            # Calculate pagination
            offset = (current_page - 1) * page_size
            parameters["limit"] = page_size
            parameters["offset"] = offset

            # Get data with pagination
            # 同値での並び順がページをまたいで安定するよう、一意なNOTIFICATION_IDをタイブレークに追加する
            tie_breaker = "" if sort_column == "NOTIFICATION_ID" else ", NOTIFICATION_ID ASC"
            list_query = (
                queries_bl_notification.SQL_QUERY_NOTIFICATION_MESSAGES + where_clause
                + f" ORDER BY {sort_column} {sort_direction}{tie_breaker} LIMIT %(limit)s OFFSET %(offset)s"
            )
            cursor.execute(list_query, parameters)
            results = cursor.fetchall()

    # Transform rows
    data_list = [notification_job_rowset(row) for row in results]

    return {
        "data": data_list,
        "total": total,
        "page": current_page,
        "page_size": page_size
    }


def notification_job_rowset(row):
    """Transform database row to response format

    Args:
        row (dict): database row

    Returns:
        dict: formatted notification job data
    """
    func_informations = json.loads(row["FUNC_INFORMATIONS"]) if row["FUNC_INFORMATIONS"] else None

    row_set = {
        "id": row["NOTIFICATION_ID"],
        "destination_id": row["DESTINATION_ID"],
        "destination_name": row["DESTINATION_NAME"],
        "destination_kind": row["DESTINATION_KIND"],
        "func_id": row["FUNC_ID"],
        "func_informations": func_informations,
        "message_informations": json.loads(row["MESSAGE_INFORMATIONS"]) if row["MESSAGE_INFORMATIONS"] else None,
        "notification_status": row["NOTIFICATION_STATUS"],
        "notification_timestamp": common.datetime_to_str(row["NOTIFICATION_TIMESTAMP"]) if row["NOTIFICATION_TIMESTAMP"] else None,
        "http_response_code": row["HTTP_RESPONSE_CODE"],
        "http_response_body": row["HTTP_RESPONSE_BODY"],
        "servicenow_method": servicenow_method(row["DESTINATION_KIND"], func_informations),
        "enable_retry": True if row["ENABLE_RETRY"] == 1 else False,
        "retry_count_limit": row["RETRY_COUNT_LIMIT"],
        "retry_count": row["RETRY_COUNT"],
        "create_timestamp": common.datetime_to_str(row["CREATE_TIMESTAMP"]),
        "create_user": row["CREATE_USER"],
        "last_update_timestamp": common.datetime_to_str(row["LAST_UPDATE_TIMESTAMP"]),
        "last_update_user": row["LAST_UPDATE_USER"],
    }

    return row_set


def servicenow_method(destination_kind, func_informations):
    """ServiceNow宛通知の送信方式(POST/PATCH)を判定する

    func_informationsの予約キー _servicenow_sys_id の有無により、
    新規登録(POST)か更新(PATCH)かが一意に決まることを利用した導出値。
    ServiceNow以外の通知方式では対象外のためNoneを返す。

    Args:
        destination_kind (str): 通知方式
        func_informations (dict): 機能詳細情報

    Returns:
        str | None: "POST" / "PATCH" / None
    """
    if destination_kind != const.DESTINATION_KIND_SERVICENOW:
        return None

    return "PATCH" if (func_informations or {}).get("_servicenow_sys_id") else "POST"
