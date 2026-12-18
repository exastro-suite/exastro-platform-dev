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

import inspect
import connexion
import globals

from common_library.common import common, bl_notification_service

MSG_FUNCTION_ID = "39"


@common.platform_exception_handler
def notification_job_get(organization_id, workspace_id, notification_id):
    """Get notification job by ID

    Args:
        organization_id (str): organization_id
        workspace_id (str): workspace_id
        notification_id (str): notification_id

    Returns:
        Response: http response
    """
    globals.logger.info(f"### func:{inspect.currentframe().f_code.co_name}")

    data = bl_notification_service.notification_job_get(
        organization_id, workspace_id, notification_id
    )

    return common.response_200_ok(data)


@common.platform_exception_handler
def notification_job_list(organization_id, workspace_id, page_size=100,
                         current_page=1, id=None, notification_status=None,
                         func_id=None, destination_id=None,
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
        Response: http response
    """
    globals.logger.info(f"### func:{inspect.currentframe().f_code.co_name}")

    data = bl_notification_service.notification_job_list(
        organization_id, workspace_id, page_size=page_size, current_page=current_page,
        id=id, notification_status=notification_status,
        func_id=func_id, destination_id=destination_id,
        destination_name=destination_name, destination_kind=destination_kind,
        http_response_code=http_response_code, http_response_body=http_response_body, retry_count=retry_count,
        from_date=from_date, to_date=to_date,
        notification_from_date=notification_from_date, notification_to_date=notification_to_date,
        last_update_from_date=last_update_from_date, last_update_to_date=last_update_to_date,
        sort_key=sort_key, sort_order=sort_order
    )

    return common.response_200_ok(data)
