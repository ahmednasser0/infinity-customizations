import re

from odoo import models

# "My Tasks" is written into Odoo - Project's, and Field Service's built on
# it - as the tasks the user is an Assignee of: ('user_ids', 'in', uid).
# Here the Assignees are the Actual Engineers, and a task is also in the My
# Tasks of its Planned Engineers until it has one - see
# project.task.infinity_engineer_user_ids. So wherever a task screen asks
# for the user's own tasks, the question is put to that field instead.
#
# Done as the action and the search view are handed to the browser, rather
# than by rewriting Odoo's records: Field Service is Enterprise and its
# records cannot be named here, and anything rewritten would be put back
# the next time the module that owns it is updated.

_MY_TASKS = re.compile(
    r"""(\(\s*)(['"])user_ids\2(\s*,\s*['"]in['"]\s*,\s*\[?\s*uid\s*\]?\s*\))""")


def infinity_my_tasks_domain(domain):
    """`domain` with every "user is an Assignee" turned into "the task is
    in the user's My Tasks"."""
    if not domain or 'user_ids' not in domain:
        return domain
    return _MY_TASKS.sub(r"\1\2infinity_engineer_user_ids\2\3", domain)


class IrActionsActWindow(models.Model):
    _inherit = 'ir.actions.act_window'

    def _get_action_dict(self):
        result = super()._get_action_dict()
        if result.get('res_model') == 'project.task' and isinstance(result.get('domain'), str):
            result['domain'] = infinity_my_tasks_domain(result['domain'])
        return result
