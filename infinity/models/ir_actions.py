import re

from odoo import models

# "My Tasks" is written into Odoo - Project's, and Field Service's built on
# it - as the tasks the user is an Assignee of: ('user_ids', 'in', uid).
# Here the Assignees are the Actual Engineers, and a task is also in the My
# Tasks of its Planned Engineers while it has no Actual Engineer: once one
# of them - or the dispatcher - fills that in, it is the Actual Engineer's
# alone. So wherever a task screen asks for the user's own tasks, it asks
# that, straight off the two fields (Planned Engineer through
# project.task.infinity_planned_user_ids, which reads it as superuser:
# only HR may read employees).
#
# Done as the action and the search view are handed to the browser, rather
# than by rewriting Odoo's records: Field Service is Enterprise and its
# records cannot be named here, and anything rewritten would be put back
# the next time the module that owns it is updated.

_MY_TASKS = re.compile(
    r"""\(\s*(['"])user_ids\1\s*,\s*['"]in['"]\s*,\s*(\[?\s*uid\s*\]?)\s*\)""")


def infinity_my_tasks_domain(domain):
    """`domain` with every "user is an Assignee" turned into "the user is
    the Actual Engineer, or planned on a task nobody has taken"."""
    if not domain or 'user_ids' not in domain:
        return domain
    return _MY_TASKS.sub(
        lambda match: ("'|', ('user_ids', 'in', {uid}), '&', ('user_ids', '=', False), "
                       "('infinity_planned_user_ids', 'in', {uid})").format(uid=match.group(2)),
        domain)


class IrActionsActWindow(models.Model):
    _inherit = 'ir.actions.act_window'

    def _get_action_dict(self):
        result = super()._get_action_dict()
        if result.get('res_model') == 'project.task' and isinstance(result.get('domain'), str):
            result['domain'] = infinity_my_tasks_domain(result['domain'])
        return result
