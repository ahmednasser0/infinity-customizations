from odoo import _, api, fields, models
from odoo.exceptions import UserError

# What makes up a logged time. Changing any of these on a line that was
# already saved is changing the time somebody logged.
_INFINITY_LOCKED_FIELDS = ('date', 'unit_amount', 'name', 'employee_id',
                           'task_id', 'project_id')


class AccountAnalyticLine(models.Model):
    _inherit = 'account.analytic.line'

    # What the time was spent under, for the screens where timesheets are
    # looked over: the SLA Sub Type of the contract behind the work.
    #
    # Not stored. It is read off the Agreement, through a path with no
    # field to watch for changes, so storing it would only be a copy going
    # stale. That makes it a column to read rather than one to sort or
    # filter by. An Agreement with no contract on it leaves this empty.
    infinity_sla_sub_type = fields.Char(
        string='SLA Sub Type', compute='_compute_infinity_sla_sub_type')

    # --- TS-LABOR ---------------------------------------------------------
    # Written by the TS-LABOR automation rules, which live in the database.
    # The x_ prefix is kept on purpose: the rules address these fields by
    # name, and renaming them would stop every one of them working.
    x_ts_audit_log = fields.Text(
        string='Audit Log',
        readonly=True,
        copy=False,
        help='Who edited / validated this timesheet line and when (written by '
             'TS-LABOR rules).',
    )
    x_ts_snapshot = fields.Text(
        string='TS Snapshot',
        readonly=True,
        copy=False,
        help='Technical: last known values '
             '(date|employee|project|task|hours|description) used by the audit '
             'rule to log old -> new changes.',
    )
    x_ts_move_id = fields.Many2one(
        comodel_name='account.move',
        string='Labor Cost Entry',
        readonly=True,
        copy=False,
        index=True,
        ondelete='set null',
        help='Journal entry created when this timesheet line was validated.',
    )

    @api.depends('task_id', 'project_id')
    def _compute_infinity_sla_sub_type(self):
        for line in self:
            agreement = line._infinity_agreement()
            line.infinity_sla_sub_type = (
                agreement.agreement_service_contract_id.name.sla_sub_type
                or False)

    def _infinity_agreement(self):
        """The Agreement this line's work falls under.

        Read off the Agreement rather than worked out again from the Sales
        Order: the Agreement already decides whether there is a contract to
        show - task, project and order all naming one customer - and a
        timesheet must not read a contract the Agreement itself refuses.
        An Agreement showing nothing leaves this blank, which is the answer.

        A line booked to a project with no task takes the first Agreement in
        that project that has a contract on it.
        """
        self.ensure_one()
        Report = self.env['infinity.technical.report']

        if self.task_id:
            return self.task_id.technical_report_ids.filtered(
                lambda report: report.report_type == 'agreement')[:1]

        if not self.project_id:
            return Report

        agreements = Report.search([
            ('report_type', '=', 'agreement'),
            ('task_id.project_id', '=', self.project_id.id),
        ])
        return agreements.filtered('agreement_service_contract_id')[:1]

    # --- Time once saved is the administrator's to change -------------------
    # Anybody may log time on a task. What they may not do is change time
    # that was logged and saved before - theirs or anyone else's: hours,
    # date, description, who or what it was for, or delete it. That is for
    # the task's Dispatcher, or a Technical Report Administrator, and whoever
    # else tries is told to ask the dispatcher.
    #
    # Held at the screens' own save - the form, the list, the task's
    # Timesheets tab, the grid - rather than on every write, because Odoo
    # itself writes to saved lines all the time: the timer adding the time
    # it measured, the cost being worked out, validation, the TS-LABOR
    # rules. Those are not a person changing a time, and must go through.
    # Deleting is held everywhere: nothing of Odoo's own deletes logged time.

    def _infinity_may_change_saved(self):
        """Whether the current user may change these saved lines: as the
        Dispatcher of every task they are on, or as a Project
        Administrator."""
        user = self.env.user
        if self.env['infinity.technical.report']._infinity_is_report_admin():
            return True
        return all(line.task_id.sudo().hard_dispatch_id.user_id == user for line in self)

    def _infinity_refuse_saved_change(self):
        """Refuse to change lines that were saved before this request -
        unless the user is their task's Dispatcher or a Technical Report
        Administrator."""
        saved = self.filtered(
            lambda line: line.id and line.create_date
            and line.create_date != self.env.cr.now())
        if not saved or saved._infinity_may_change_saved():
            return
        dispatchers = saved.task_id.sudo().hard_dispatch_id
        raise UserError(_(
            'This time was already logged and saved, so it cannot be changed '
            'or deleted. Contact the dispatcher of the task to correct it: '
            '%(dispatchers)s.',
            dispatchers=', '.join(dispatchers.mapped('name'))
            or _('the task has no dispatcher - ask the admin')))

    # --- Time on a task, in the task's chatter ------------------------------
    # The task's Timesheets tab is a list of lines, which the task's own
    # tracking does not follow: each line says on its task what was logged,
    # changed or deleted.

    def _infinity_line_text(self):
        self.ensure_one()
        return _('%(employee)s, %(date)s, %(time)s%(name)s',
                 employee=self.employee_id.name or self.user_id.name or '',
                 date=self.date or '',
                 time='%d:%02d' % divmod(round((self.unit_amount or 0) * 60), 60),
                 name=(' - %s' % self.name) if self.name and self.name != '/' else '')

    def _infinity_tell_task(self, message):
        for line in self.sudo().filtered('task_id'):
            line.task_id._infinity_post(message % line._infinity_line_text()
                                        if '%s' in message else message)

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines._infinity_tell_task(_('Time logged: %s'))
        return lines

    def write(self, vals):
        if self.env.context.get('infinity_user_edit') and any(
                name in vals for name in _INFINITY_LOCKED_FIELDS):
            self._infinity_refuse_saved_change()
        watched = any(name in vals for name in _INFINITY_LOCKED_FIELDS)
        before = ({line.id: line._infinity_line_text() for line in self.sudo().filtered('task_id')}
                  if watched else {})
        result = super().write(vals)
        for line in self.sudo().filtered(lambda line: line.id in before):
            now = line._infinity_line_text()
            if now != before[line.id]:
                line.task_id._infinity_post(_(
                    'Time changed: %(before)s → %(after)s',
                    before=before[line.id], after=now))
        return result

    def unlink(self):
        # a line with no time on it - a timer started and thrown away -
        # holds nothing anybody logged
        self.filtered('unit_amount')._infinity_refuse_saved_change()
        gone = [(line.task_id, line._infinity_line_text())
                for line in self.sudo().filtered('task_id')]
        result = super().unlink()
        for task, text in gone:
            if task.exists():
                task._infinity_post(_('Time deleted: %s', text))
        return result

    def web_save(self, vals, specification, next_id=None):
        return super(AccountAnalyticLine, self.with_context(
            infinity_user_edit=True)).web_save(vals, specification, next_id=next_id)

    def web_save_multi(self, vals_list, specification):
        return super(AccountAnalyticLine, self.with_context(
            infinity_user_edit=True)).web_save_multi(vals_list, specification)

    def grid_update_cell(self, *args, **kwargs):
        """Lowering a cell in the timesheet grid takes time off what was
        logged, which is the dispatcher's to do. Raising it logs more, which
        anybody may."""
        domain = kwargs.get('domain', args[0] if args else None)
        value = kwargs.get('value', args[2] if len(args) > 2 else None)
        if isinstance(value, (int, float)) and value < 0 and domain is not None:
            self.search(domain)._infinity_refuse_saved_change()
        return super().grid_update_cell(*args, **kwargs)
