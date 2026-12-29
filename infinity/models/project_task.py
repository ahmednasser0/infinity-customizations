from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import html2plaintext


class ProjectTask(models.Model):
    _inherit = 'project.task'

    def _track_get_fields(self):
        from .mail_tracking import infinity_track_fields
        return infinity_track_fields(self, super()._track_get_fields())

    def _mail_track_get_field_sequence(self, fname):
        from .mail_tracking import infinity_track_sequence
        return infinity_track_sequence(super()._mail_track_get_field_sequence(fname))

    # --- What the Infinity role lets a person do on a task ----------------
    # A User writes nothing on a task - see models/res_users.py for the
    # roles - with two exceptions: the time they log, and putting
    # themselves in its Actual Engineer while it has none, once a
    # dispatcher has planned them on it. They create no
    # task and delete none. A Dispatcher sees every task and creates them,
    # and changes the ones they are the Dispatcher of; an Administrator
    # changes any.
    #
    # Held at the screens' own save, as the timesheet rule is: what Odoo
    # itself writes on a task while a User works - the timer, the chatter -
    # is not a person editing it.

    infinity_task_locked = fields.Boolean(
        string='Locked', compute='_compute_infinity_task_locked')
    infinity_can_assign_me = fields.Boolean(
        string='Can Add Me', compute='_compute_infinity_can_assign_me')

    @api.model
    def _infinity_may_create_tasks(self):
        """Whether the current user may create tasks: a Dispatcher or an
        Administrator."""
        return self.env.su or self.env.user._infinity_role() in ('dispatcher', 'admin')

    def _infinity_may_edit_tasks(self):
        """Whether the current user may change these tasks: an
        Administrator any task, a Dispatcher the ones they are the
        Dispatcher of - every task is theirs to see, only those to change
        (security/infinity_rules.xml says the same to the database)."""
        role = self.env.user._infinity_role()
        if self.env.su or role == 'admin':
            return True
        if role != 'dispatcher':
            return False
        return all(not task._origin.id
                   or task.sudo().hard_dispatch_id.user_id == self.env.user
                   for task in self)

    @api.depends('hard_dispatch_id')
    @api.depends_context('uid')
    def _compute_infinity_task_locked(self):
        for task in self:
            task.infinity_task_locked = not task._infinity_may_edit_tasks()

    @api.model
    def default_get(self, fields_list):
        """A Dispatcher's new task names them as its Dispatcher, as create()
        does - shown on the form from the start."""
        values = super().default_get(fields_list)
        if 'hard_dispatch_id' in fields_list and not values.get('hard_dispatch_id'):
            mine = self._infinity_dispatcher_employee()
            if mine:
                values['hard_dispatch_id'] = mine.id
        return values

    @api.model
    def _infinity_dispatcher_employee(self):
        """The current user's employee, when they are a Dispatcher."""
        if self.env.su or self.env.user._infinity_role() != 'dispatcher':
            return self.env['hr.employee']
        employees = self.env.user.sudo().employee_ids
        return employees.filtered(
            lambda employee: employee.company_id == self.env.company)[:1] or employees[:1]

    # Not on 'user_ids', on purpose. The form keeps Actual Engineer open to
    # a planned engineer only while this is true, and the web client asks
    # again at the moment of saving - leaving out of the save any field it
    # then finds read-only. Worked out again as they pick themselves, this
    # turned false (the task no longer looked untaken), the field read-only,
    # and the choice was dropped from the save without a word. So it answers
    # for the task as saved, and keeps that answer while it is edited; the
    # save itself is checked in _infinity_self_assign_ok.
    @api.depends('pre_dispatch_ids')
    @api.depends_context('uid')
    def _compute_infinity_can_assign_me(self):
        """Whether the current user may put themselves in this task's
        Actual Engineer: planned on it, and nobody taken it yet."""
        mine = self.env.user.sudo().employee_ids
        for task in self:
            task.infinity_can_assign_me = bool(
                mine & task.sudo().pre_dispatch_ids and not task._origin.user_ids)

    def _infinity_self_assign_ok(self, commands):
        """Whether these user_ids commands do no more than put the current
        user, alone, into the empty Actual Engineer of tasks they are
        planned on."""
        uid = self.env.uid
        for task in self:
            if not task.infinity_can_assign_me:
                return False
            ids = set(task.user_ids.ids)
            for command in commands or []:
                if not isinstance(command, (list, tuple)):
                    return False
                code = command[0]
                if code == 4:
                    ids.add(command[1])
                elif code == 3:
                    ids.discard(command[1])
                elif code == 6:
                    ids = set(command[2] or [])
                elif code == 5:
                    ids = set()
                else:
                    return False
            if ids != {uid}:
                return False
        return True

    _INFINITY_TASK_OPEN = {'timesheet_ids'}

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        """Lock every field of a task's form for a User, the time they log
        apart - the way infinity.technical.report locks a closed report.
        And have every My Tasks filter read the Planned Engineers too - see
        ir_actions.py."""
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type == 'search':
            from .ir_actions import infinity_my_tasks_domain
            for node in arch.xpath('//filter[@domain]'):
                node.set('domain', infinity_my_tasks_domain(node.get('domain')))
            return arch, view
        if view_type != 'form':
            return arch, view
        nodes = arch.xpath('//field[not(ancestor::field)]')
        for node in nodes:
            if node.get('name') in self._INFINITY_TASK_OPEN | {
                    'infinity_task_locked', 'infinity_can_assign_me'}:
                continue
            current = (node.get('readonly') or '').strip()
            if current in ('1', 'True', 'true'):
                continue
            # the Actual Engineer stays open to a planned engineer while
            # nobody has taken the task - offering them themselves only
            lock = 'infinity_task_locked'
            if node.get('name') == 'user_ids':
                lock = '(infinity_task_locked and not infinity_can_assign_me)'
                usual = node.get('domain') or self._fields['user_ids'].domain or []
                node.set('domain', "[('id', '=', uid)] if infinity_task_locked else %s"
                         % (usual if isinstance(usual, str) else repr(usual)))
            node.set('readonly', '(%s) or %s' % (current, lock) if current else lock)
        for flag in ('infinity_task_locked', 'infinity_can_assign_me'):
            if nodes and not arch.xpath("//field[@name='%s']" % flag):
                holder = nodes[0].getparent()
                holder.insert(holder.index(nodes[0]), arch.makeelement(
                    'field', {'name': flag, 'invisible': '1'}))
        return arch, view

    def _infinity_refuse_task_edit(self, vals=None):
        """Refuse a create (vals None, on an empty recordset) or a change
        the user's role does not allow."""
        if vals is not None and not (set(vals) - self._INFINITY_TASK_OPEN):
            return
        # a planned engineer putting themselves in the empty Actual Engineer
        if (vals is not None and self and 'user_ids' in vals
                and not (set(vals) - self._INFINITY_TASK_OPEN - {'user_ids'})
                and self._infinity_self_assign_ok(vals['user_ids'])):
            return
        if not self:
            if self._infinity_may_create_tasks():
                return
        elif self._infinity_may_edit_tasks():
            return
        if self.env.user._infinity_role() == 'dispatcher':
            raise UserError(_(
                'You are not the Dispatcher of this task, so you can see it '
                'but not change it.'))
        raise UserError(_(
            'Only a Dispatcher can create or change a task. You can log your '
            'time on it, and add yourself as Actual Engineer once you are '
            'planned on it.'))

    @api.model
    def name_create(self, name):
        self._infinity_refuse_task_edit()
        return super().name_create(name)

    def unlink(self):
        if not self.env.su:
            self._infinity_refuse_task_edit()
        return super().unlink()

    def web_save_multi(self, vals_list, specification):
        for vals in vals_list:
            self._infinity_refuse_task_edit(vals)
        return super().web_save_multi(vals_list, specification)

    def web_save(self, vals, specification, next_id=None):
        """Hold a save to what the user's role allows, and the Timesheets
        tab to the rule account.analytic.line keeps: time once saved is
        changed only by the task's Dispatcher or an Administrator. New
        lines go through - anybody logs time.

        Only the rows this save changes or removes are looked at, so a save
        that moves nothing logged is not stopped by it.
        """
        from .account_analytic_line import _INFINITY_LOCKED_FIELDS
        if vals or not self:
            # a new task is a create, whatever it carries
            self._infinity_refuse_task_edit(vals if self else None)
        edited, removed = [], []
        for command in vals.get('timesheet_ids') or []:
            if not isinstance(command, (list, tuple)) or len(command) < 2:
                continue
            if command[0] == 1 and any(
                    name in (command[2] or {}) for name in _INFINITY_LOCKED_FIELDS):
                edited.append(command[1])
            elif command[0] in (2, 3):
                removed.append(command[1])
        Line = self.env['account.analytic.line']
        if edited or removed:
            lines = Line.browse(edited).exists() | Line.browse(removed).exists().filtered('unit_amount')
            lines._infinity_refuse_saved_change()
        return super().web_save(vals, specification, next_id=next_id)

    # Odoo's Assignees are the Actual Engineers: the users who make the
    # visit. They were the Dispatcher until 1.27, and hard_dispatch_id below
    # the Actual Engineer; the two were swapped then. Tasks made before that
    # were left holding their values as they were.
    # NOTE: use an int sequence rather than tracking=True - on this Odoo
    # build passing the bare boolean breaks ir.model.fields reflection
    # (InvalidTextRepresentation: invalid input syntax for type integer: "true")
    user_ids = fields.Many2many(string='Actual Engineer', tracking=10)

    # One Actual Engineer per task. The field stays Odoo's Assignees - a
    # Many2many that My Tasks, notifications, personal stages and the
    # record rules here are built on - but holds one person: picking a
    # second on the form puts them in place of the first, and a save with
    # two is refused from anywhere. Only a write of the field is checked,
    # so an older task holding several is not stopped for anything else.
    @api.onchange('user_ids')
    def _onchange_infinity_one_engineer(self):
        for task in self:
            if len(task.user_ids) > 1:
                added = task.user_ids - task._origin.user_ids
                task.user_ids = (added or task.user_ids)[-1:]

    @api.constrains('user_ids')
    def _check_infinity_one_engineer(self):
        for task in self:
            if len(task.user_ids) > 1:
                raise ValidationError(_(
                    'A task has one Actual Engineer. %(task)s has %(engineers)s - '
                    'keep one of them.',
                    task=task.display_name,
                    engineers=', '.join(task.user_ids.mapped('name'))))

    pre_dispatch_ids = fields.Many2many(
        'hr.employee',
        'project_task_pre_dispatch_employee_rel',
        'task_id',
        'employee_id',
        string='Planned Engineer',
        help='Pre Dispatch Assignees',
        tracking=20,
    )

    # The users of the Planned Engineers, for My Tasks to search by - see
    # ir_actions.py. Not stored and not on any screen: it reads Planned
    # Engineer as it stands. It exists because Planned Engineer holds
    # employees, and only HR may read employees: a search reaching into
    # them would fail for every engineer, so this answers it as superuser.
    infinity_planned_user_ids = fields.Many2many(
        'res.users', string='Planned Engineer Users',
        compute='_compute_infinity_planned_user_ids',
        search='_search_infinity_planned_user_ids')

    @api.depends('pre_dispatch_ids', 'pre_dispatch_ids.user_id')
    def _compute_infinity_planned_user_ids(self):
        for task in self:
            task.infinity_planned_user_ids = task.sudo().pre_dispatch_ids.user_id

    # The user of the Dispatcher, for the record rules to filter by - read
    # as superuser for the same reason as the Planned Engineer users above.
    infinity_dispatcher_user_id = fields.Many2one(
        'res.users', string='Dispatcher User',
        compute='_compute_infinity_dispatcher_user_id',
        search='_search_infinity_dispatcher_user_id')

    @api.depends('hard_dispatch_id', 'hard_dispatch_id.user_id')
    def _compute_infinity_dispatcher_user_id(self):
        for task in self:
            task.infinity_dispatcher_user_id = task.sudo().hard_dispatch_id.user_id

    @api.model
    def _infinity_user_ids_of(self, operator, value):
        """(operator, user ids) of a search on one of the two fields above,
        in the shapes Odoo 19 hands them: 'in' / 'not in' with an
        OrderedSet, or '=' / '!=' with a single id."""
        if operator in ('=', '!='):
            operator = 'in' if operator == '=' else 'not in'
        if operator not in ('in', 'not in'):
            raise UserError(_('This can only be searched by user.'))
        if isinstance(value, models.BaseModel):
            ids = value.ids
        elif isinstance(value, (str, bytes)) or not hasattr(value, '__iter__'):
            ids = [value]
        else:
            ids = list(value)
        return operator, [uid for uid in ids if isinstance(uid, int) and uid]

    def _infinity_employees_of(self, user_ids):
        return self.env['hr.employee'].sudo().with_context(active_test=False).search(
            [('user_id', 'in', user_ids)]) if user_ids else self.env['hr.employee']

    def _search_infinity_dispatcher_user_id(self, operator, value):
        operator, ids = self._infinity_user_ids_of(operator, value)
        return [('hard_dispatch_id', operator, self._infinity_employees_of(ids).ids)]

    def _search_infinity_planned_user_ids(self, operator, value):
        operator, ids = self._infinity_user_ids_of(operator, value)
        return [('pre_dispatch_ids', operator, self._infinity_employees_of(ids).ids)]

    def _infinity_tell_planned(self, before):
        """Tell the engineers newly planned on these tasks, and let them
        in: followers of the task, so they can open it wherever its project
        is only open to those invited, and told in their inbox.

        `before` is {task id: the Planned Engineers it had}."""
        for task in self.sudo():
            if task.user_ids:
                # already taken: planned engineers no longer see it
                continue
            new = task.pre_dispatch_ids - before.get(task.id, self.env['hr.employee'])
            partners = new.user_id.partner_id
            if not partners:
                continue
            task.message_subscribe(partner_ids=partners.ids)
            task.message_post(
                body=_('You are planned on this task. Open it and put yourself in '
                       'Actual Engineer if you are taking it: %s', task.display_name),
                partner_ids=partners.ids,
                message_type='comment', subtype_xmlid='mail.mt_note')
            # and an activity each: it shows on the engineer's clock in the
            # top bar whatever their notification setting, where a message
            # set to be handled by email shows nothing in Odoo at all
            for user in new.user_id:
                task.activity_schedule(
                    'mail.mail_activity_data_todo', user_id=user.id,
                    summary=self._INFINITY_PLANNED_SUMMARY,
                    note=_('Put yourself in Actual Engineer if you are taking this task.'))

    _INFINITY_PLANNED_SUMMARY = 'Planned on this task'

    def _infinity_settle_planned(self):
        """Once a task has its Actual Engineer, the planned engineers'
        activities are settled: done for whoever took it, gone for the rest,
        who no longer see the task."""
        Activity = self.env['mail.activity'].sudo()
        for task in self.sudo().filtered('user_ids'):
            activities = Activity.search([
                ('res_model', '=', 'project.task'), ('res_id', '=', task.id),
                ('summary', '=', self._INFINITY_PLANNED_SUMMARY)])
            taken = activities.filtered(lambda activity: activity.user_id in task.user_ids)
            (activities - taken).unlink()
            if taken:
                taken.action_feedback(feedback=_('Taken as Actual Engineer.'))
    # The number the visit was raised under. Typed here and read from the
    # Technical Report, so one visit carries one number wherever it is seen.
    # Numbered by the system as the task is made - see create() - and not
    # typed: 0001-12-2026, a running number then the month and the year the
    # task was made in. A sub-task is part of its parent's work order, so it
    # carries the parent's number, at any depth. Not copied, so a duplicated
    # task takes a number of its own - or its parent's, if it is a sub-task.
    work_order_no = fields.Char(
        string='Work Order No', readonly=True, copy=False, index='btree_not_null')

    # Who dispatched the visit. Set by a Dispatcher or an Administrator, like
    # everything else on a task - and the dispatcher is the one who corrects
    # the time logged on it (account_analytic_line.py).
    hard_dispatch_id = fields.Many2one(
        'hr.employee',
        string='Dispatcher',
        help='Who dispatched the visit.',
        tracking=30,
    )
    infinity_report_admin = fields.Boolean(
        string='Technical Report Administrator',
        compute='_compute_infinity_report_admin')

    @api.depends_context('uid')
    def _compute_infinity_report_admin(self):
        self.infinity_report_admin = self.env['infinity.technical.report']._infinity_is_report_admin()

    def _infinity_engineers(self):
        """The Actual Engineers as employees: for each engineer user, their
        employee in the task's company, or their first one."""
        self.ensure_one()
        employees = self.env['hr.employee']
        for user in self.sudo().user_ids:
            own = user.employee_ids
            employees |= own.filtered(
                lambda employee: employee.company_id == self.company_id)[:1] or own[:1]
        return employees

    # The first Actual Engineer's own ID, filled in as soon as one is chosen
    # and not editable by hand. It stays a Many2one to hr.employee - the view
    # passes show_actual_engineer_id so it displays the code rather than the
    # name (see hr_employee.py).
    actual_engineer_id_code = fields.Many2one(
        'hr.employee',
        string='Actual Engineer ID',
        compute='_compute_actual_engineer_id_code',
        store=True,
    )

    @api.depends('user_ids', 'user_ids.employee_ids.actual_engineer_ids')
    def _compute_actual_engineer_id_code(self):
        for task in self:
            engineer = task._infinity_engineers().filtered('actual_engineer_ids')[:1]
            task.actual_engineer_id_code = engineer or False

    # More than one engineer can go along on a visit, so this is a list.
    # Its own relation table, named like the Planned Engineer one above.
    fse_accompany_ids = fields.Many2many(
        'hr.employee',
        'project_task_fse_accompany_employee_rel',
        'task_id',
        'employee_id',
        string='FSE Accompany',
        tracking=40,
    )

    visit_type = fields.Selection([
        ('pm', 'PM'),
        ('emergency', 'EM'),
        ('rv', 'RV'),
        ('labor', 'Labor'),
        ('installation', 'Installation'),
        ('inspection', 'Inspection'),
        ('work_shop', 'Work Shop'),
        ('site_survey', 'Site Survey'),
        ('premis', 'Premis'),
    ], string='Visit Type')
    # Not required here, on purpose. project.task is a table this module
    # arrived late to: every task made before the field existed has no visit
    # type, and there is no value among the nine that honestly describes a
    # task that was never a visit. A required field cannot have its NOT NULL
    # constraint added while those rows are there, so every upgrade logged
    # 'column visit_type ... contains null values' as an ERROR and left the
    # constraint off anyway. The form asks for it instead - see
    # views/project_task_views.xml - which is where the answer was ever
    # actually being demanded.

    # --- Visit count ------------------------------------------------------
    # PM, EM and RV are the visits a contract is measured in, so those are
    # the ones worth counting. The rest are still available on a task, they
    # just carry no allowance to count against.
    COUNTED_VISIT_TYPES = ('pm', 'emergency', 'rv')

    # Each counted visit type spends the contract's allowance of its own
    # kind: a PM visit comes off Limited PM Visits, and so on. The field
    # named here is the one carried on the Sales Order's copy of the
    # contract, so the allowance is the one that order was sold with.
    VISIT_ALLOWANCE_FIELD = {
        'pm': 'service_contract_limited_pm_visits',
        'emergency': 'service_contract_limited_em_visits',
        'rv': 'service_contract_limited_rv_visits',
    }
    # EM alone can be sold without a limit at all.
    VISIT_UNLIMITED_FIELD = {
        'emergency': 'service_contract_unlimited_em_visits',
    }

    visit_count = fields.Integer(
        string='Visits', compute='_compute_visit_count')
    visit_over_allowance = fields.Boolean(
        string='Over the Allowance', compute='_compute_visit_count')
    visit_count_display = fields.Char(
        string='Visits Used', compute='_compute_visit_count')
    visit_count_label = fields.Char(
        string='Visits Label', compute='_compute_visit_count')
    # How many of them the contract never allowed for, shown beside the
    # count rather than folded into it: '12 / 12' and '+3' say different
    # things, and the second is the one somebody has to answer for.
    visit_over_count = fields.Integer(
        string='Visits Over', compute='_compute_visit_count')
    visit_over_display = fields.Char(
        string='Visits Over the Allowance', compute='_compute_visit_count')

    def _visit_allowance(self):
        """How many visits of this task's type the contract allows, as
        (allowed, unlimited).

        Read off the Sales Order's own copy of the contract, so an allowance
        edited on one order applies to that order's visits. allowed is 0
        where there is no contract behind the task, or none covering this
        kind of visit.
        """
        self.ensure_one()
        if self.visit_type not in self.COUNTED_VISIT_TYPES:
            return 0, False
        order = self._infinity_sale_order()
        if not order:
            return 0, False
        unlimited_field = self.VISIT_UNLIMITED_FIELD.get(self.visit_type)
        if unlimited_field and order[unlimited_field]:
            return 0, True
        return order[self.VISIT_ALLOWANCE_FIELD[self.visit_type]], False

    @api.depends('visit_type', 'project_id', 'partner_id')
    def _compute_visit_count(self):
        labels = dict(self._fields['visit_type'].selection)
        for task in self:
            counted = task.visit_type in task.COUNTED_VISIT_TYPES
            allowed, unlimited = task._visit_allowance()

            used = len(task._visit_siblings())
            task.visit_count = used
            task.visit_over_allowance = bool(allowed) and used > allowed
            over = used - allowed if task.visit_over_allowance else 0
            task.visit_over_count = over
            task.visit_over_display = '+%s' % over if over else False

            if not counted:
                task.visit_count_display = str(used)
            elif unlimited:
                task.visit_count_display = _('%s / Unlimited', used)
            elif allowed:
                task.visit_count_display = '%s / %s' % (used, allowed)
            else:
                # no contract behind this task, or none that allows this
                # kind of visit - count them, but against nothing
                task.visit_count_display = str(used)

            if not counted:
                task.visit_count_label = _('Visits')
            elif task.visit_over_allowance:
                task.visit_count_label = _(
                    '%s Visits - Over Limit', labels.get(task.visit_type))
            else:
                task.visit_count_label = _('%s Visits', labels.get(task.visit_type))

    def _visit_siblings(self):
        """Every task standing for a visit of this task's type - this one
        included - for the same customer on the same project.

        Every kind of visit is counted, not only the three the contract sets
        an allowance for: a Site Survey has no allowance to be measured
        against, but how many have been done is still worth knowing. What
        the allowance changes is how the number is read out, not whether it
        is kept.

        A visit only means something against the contract it is spent on, so
        the count is kept to the project and customer the task belongs to
        rather than every task of that type in the database.
        """
        self.ensure_one()
        project = self.project_id._origin
        if not self.visit_type or not project:
            return self.env['project.task']

        domain = [
            ('visit_type', '=', self.visit_type),
            ('project_id', '=', project.id),
        ]
        partner = self.partner_id._origin
        if partner:
            domain.append(('partner_id', '=', partner.id))
        return self.env['project.task'].search(domain)

    def action_open_visit_count(self):
        """List the visits behind the number on the button."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.visit_count_label,
            'res_model': 'project.task',
            'view_mode': 'list,form',
            'domain': [('id', 'in', self._visit_siblings().ids)],
            'context': {'create': False},
        }

    @api.onchange('visit_type')
    def _onchange_visit_allowance(self):
        """Say so, there and then, when this visit takes the contract past
        its allowance.

        A warning, never a refusal: nothing here stops the task being saved,
        an extra visit is a real thing that happens - it just should not pass
        unnoticed.

        Raised only when the visit type itself is picked. Watching the
        project and the customer as well meant the dialog came back on every
        edit that touched them, which is no warning at all - it is a door in
        the way of saving.
        """
        if self.visit_type == self._origin.visit_type:
            return
        allowed, unlimited = self._visit_allowance()
        if not allowed or unlimited:
            return

        siblings = self._visit_siblings()
        used = len(siblings)
        if self._origin not in siblings:
            # this one is about to join them
            used += 1
        if used <= allowed:
            return

        label = dict(self._fields['visit_type'].selection).get(self.visit_type)
        return {
            'warning': {
                # a notification, not a modal: it appears in the corner and
                # fades, leaving the form - and the Save button - alone
                'type': 'notification',
                'title': _('Visit allowance exceeded'),
                'message': _(
                    'The contract allows %(allowed)s %(visit_type)s visits, and '
                    'this one makes %(used)s.\n\n'
                    'Saving is still possible - the extra visits are simply not '
                    'covered by the contract.',
                    allowed=allowed,
                    visit_type=label,
                    used=used,
                ),
            },
        }

    # --- Visit history ----------------------------------------------------
    # The number on the task's Visit History button: how many times this
    # machine has been visited for this customer before today.
    visit_history_count = fields.Integer(
        string='Past Visits', compute='_compute_visit_history_count')

    @api.depends('partner_id', 'project_id', 'parent_id',
                 'technical_report_ids.machine_serial_number',
                 'technical_report_ids.visit_date')
    def _compute_visit_history_count(self):
        for task in self:
            task.visit_history_count = len(task._past_visits())

    def _machine_serials(self):
        """The machines this task is about, by serial number."""
        self.ensure_one()
        serials = {
            (serial or '').strip()
            for serial in self._origin.technical_report_ids.mapped(
                'machine_serial_number')
        }
        serials.discard('')
        if serials:
            return serials

        # a task whose readings have not been drawn up yet - ask the order,
        # and only then the contract behind it. Same order of asking as the
        # report's own, so the two cannot name different machines.
        order = self._infinity_sale_order()
        if not order:
            return set()
        serial = (order.service_contract_machine_serial_number
                  or order.service_contract_id.machine_serial_number or '').strip()
        return {serial} if serial else set()

    def _past_visits(self):
        """Earlier visits to this machine, for this customer, on this project.

        Read off the serial stored on each report rather than by working
        out every candidate task's contract: that number is written when the
        task is created and it is searchable, while asking the contract once
        per candidate would be hundreds of queries to answer one question.

        Neither this task nor the rest of its own job is among them. A
        parent and its sub-tasks are one visit broken into steps - Task No
        reads them 1, 2, 3 for that reason - so counting them as visits of
        their own would have a job with three sub-tasks show up four times.
        """
        self.ensure_one()
        Task = self.env['project.task']
        partner = self.partner_id._origin.commercial_partner_id
        project = self.project_id._origin
        serials = self._machine_serials()
        mine = self._infinity_own_report()
        if not partner or not project or not serials or not mine.visit_date:
            return Task

        # Before this one, by the day the visit happened rather than the day
        # somebody got round to typing it in. Two visits on the same day are
        # put in the order they were written up, so neither reads the other
        # as having come first.
        reports = self.env['infinity.technical.report'].search([
            ('report_type', '=', 'technical_report'),
            ('machine_serial_number', 'in', list(serials)),
            ('task_id.project_id', '=', project.id),
            '|',
            ('visit_date', '<', mine.visit_date),
            '&', ('visit_date', '=', mine.visit_date), ('id', '<', mine.id),
        ])
        tasks = reports.mapped('task_id').filtered(
            lambda other: other.partner_id.commercial_partner_id == partner)
        return tasks - self._infinity_own_job()

    def _infinity_own_report(self):
        """This task's own Technical Report - the one the history is read
        against, for its visit date and its place in the day."""
        self.ensure_one()
        # active_test=False: an archived report is still this task's report.
        # Without it the history would read the task as having none.
        return self._origin.with_context(
            active_test=False).technical_report_ids.filtered(
            lambda report: report.report_type == 'technical_report')[:1]

    def _infinity_own_job(self):
        """This task and the rest of the job it belongs to.

        The parent if it has one, every sub-task under that parent, and this
        task itself - the whole family, because any of them standing in the
        history would be this same visit counted twice.
        """
        self.ensure_one()
        task = self._origin
        root = task.parent_id or task
        return root | root.child_ids | task

    technical_report_ids = fields.One2many(
        'infinity.technical.report', 'task_id', string='Technical Reports')

    @api.model_create_multi
    def create(self, vals_list):
        # A Dispatcher changes only the tasks they dispatch (see
        # security/infinity_rules.xml), so a task one of them makes names
        # them as its Dispatcher unless they name somebody: otherwise it
        # would be closed to them the moment it was made.
        mine = self.env['hr.employee']
        if 'default_hard_dispatch_id' not in self.env.context:
            mine = self._infinity_dispatcher_employee()
        for vals in vals_list:
            if mine and not vals.get('hard_dispatch_id'):
                vals['hard_dispatch_id'] = mine.id
            if not vals.get('work_order_no'):
                parent_id = vals.get('parent_id') or (
                    'parent_id' not in vals and self.env.context.get('default_parent_id'))
                vals['work_order_no'] = self._infinity_work_order_for(parent_id)
        tasks = super().create(vals_list)
        # as superuser: whoever makes a task gets its two reports, whatever
        # their Technical Report rights - see security/infinity_groups.xml
        Report = self.env['infinity.technical.report'].sudo()
        for task in tasks:
            Report.create([
                {'name': 'Agreement', 'task_id': task.id, 'report_type': 'agreement'},
                {'name': 'Technical Report', 'task_id': task.id, 'report_type': 'technical_report'},
            ])
        tasks._infinity_tell_planned({})
        return tasks

    def _infinity_post(self, body):
        """Post a note on the task's chatter as superuser, under the name of
        whoever did it - see infinity.technical.report._infinity_post."""
        self.ensure_one()
        self.sudo().message_post(
            body=body, author_id=self.env.user.partner_id.id,
            message_type='comment', subtype_xmlid='mail.mt_note')

    def _infinity_work_order_for(self, parent_id):
        """The Work Order No for a task under `parent_id`: the parent's own,
        or the next in the series for a task with no parent - or under a
        parent that has none."""
        parent = self.browse(parent_id).exists() if parent_id else self.browse()
        if parent.work_order_no:
            return parent.work_order_no
        return self.env['ir.sequence'].sudo().next_by_code('infinity.work.order')

    def _infinity_set_work_order(self, number):
        """Give these tasks, and every sub-task under them, `number`."""
        family = self.with_context(active_test=False)
        tasks = family
        while family:
            family = family.child_ids - tasks
            tasks |= family
        tasks.filtered(lambda task: task.work_order_no != number).write(
            {'work_order_no': number})

    def write(self, vals):
        """A task moved under another takes that one's Work Order No, and
        its sub-tasks with it. A sub-task made a task of its own again
        takes a new number: it is no longer part of that work order."""
        before = {task.id: task.parent_id for task in self} if 'parent_id' in vals else {}
        planned = ({task.id: task.pre_dispatch_ids for task in self.sudo()}
                   if 'pre_dispatch_ids' in vals else None)
        described = ({task.id: html2plaintext(task.description or '').strip() for task in self}
                     if 'description' in vals else None)
        result = super().write(vals)
        if described is not None:
            # rich text, which the chatter's tracking cannot show
            for task in self:
                text = html2plaintext(task.description or '').strip()
                if text != described.get(task.id, ''):
                    task._infinity_post(
                        _('Description changed to: %s', text) if text
                        else _('Description cleared'))
        if planned is not None:
            self._infinity_tell_planned(planned)
        if 'user_ids' in vals:
            self._infinity_settle_planned()
        # only the tasks whose parent actually changed: a write that hands
        # back the same parent - or no parent to a task that had none - is
        # not a move, and must not cost a task its number
        for task in self.filtered(lambda task: task.id in before
                                  and task.parent_id != before[task.id]):
            task._infinity_set_work_order(
                task._infinity_work_order_for(task.parent_id.id))
        return result

    def action_timer_start(self):
        """Note the time the visit began, on the way to starting the timer.

        Start is pressed on the task, and the time it records belongs on the
        task's Technical Report, where the engineer writes the visit up. Only
        the first Start counts: an engineer who stops for lunch and starts
        again has not begun a second visit.

        The timer itself is Odoo's (timer.mixin, through timesheet_grid) and
        is left entirely alone - whatever it did before, it still does.
        """
        result = super().action_timer_start()
        now = fields.Datetime.now()
        for task in self:
            report = task._get_technical_report(
                'technical_report', 'Technical Report')
            if report and not report.visit_start:
                # the stamp is the system's, whoever pressed Start
                report.sudo().visit_start = now
        return result

    def _get_technical_report(self, report_type, name):
        """Return this task's report of the given type, creating it if the
        task predates the module (or the record was deleted)."""
        self.ensure_one()
        # active_test=False, or archiving a report would hide it from its own
        # task and the button below would quietly make a second one.
        report = self.with_context(
            active_test=False).technical_report_ids.filtered(
            lambda r: r.report_type == report_type)[:1]
        if not report:
            # as superuser, like the two made with the task: opening a
            # task's report is not something only some people may do
            report = self.env['infinity.technical.report'].sudo().create({
                'name': name,
                'task_id': self.id,
                'report_type': report_type,
            }).sudo(False)
        # The contract's IT serial, offered where the report has none. Done
        # on the way to opening it rather than in a compute - see
        # technical_report.it_serial_number for why. As superuser, for the
        # same reason.
        report.sudo()._infinity_fill_it_serial()
        return report

    def action_open_agreement(self):
        self.ensure_one()
        agreement = self._get_technical_report('agreement', 'Agreement')
        return {
            'type': 'ir.actions.act_window',
            'name': 'Agreement',
            'res_model': 'infinity.technical.report',
            'view_mode': 'form',
            'views': [(self.env.ref('infinity.infinity_technical_report_view_form_agreement').id, 'form')],
            'res_id': agreement.id,
            'target': 'current',
            'context': {
                'default_task_id': self.id,
                'default_report_type': 'agreement',
                'create': False,
                'delete': False,
                'default_name': 'Agreement',
            },
        }

    def action_open_technical_report(self):
        self.ensure_one()
        report = self._get_technical_report('technical_report', 'Technical Report')
        # The machine may have gone out on a delivery since this report was
        # last looked at, and the serial only appears then. Where the order
        # behind the task is not the Agreement's own one there is no field
        # path to watch, so the answer is worked out again here.
        report.sudo()._compute_machine_serial_number()
        return {
            'type': 'ir.actions.act_window',
            'name': 'Technical Report',
            'res_model': 'infinity.technical.report',
            'view_mode': 'form',
            'views': [(self.env.ref('infinity.infinity_technical_report_view_form_technical_report').id, 'form')],
            'res_id': report.id,
            'target': 'current',
            'context': {
                'default_task_id': self.id,
                'default_report_type': 'technical_report',
                'create': False,
                'delete': False,
                'default_name': 'Technical Report',
            },
        }

    def action_open_visit_history(self):
        """List the Technical Reports of the visits that came before.

        The button's number and this list answer the same question, so they
        are built from the same method - they cannot disagree.
        """
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Visit History'),
            'res_model': 'infinity.technical.report',
            'view_mode': 'list,form',
            'views': [
                (self.env.ref('infinity.infinity_technical_report_view_list_all').id, 'list'),
                (self.env.ref('infinity.infinity_technical_report_view_form_technical_report').id, 'form'),
            ],
            'domain': [
                ('report_type', '=', 'technical_report'),
                ('task_id', 'in', self._past_visits().ids),
            ],
            'target': 'current',
            'context': {'create': False, 'delete': False},
        }

    # --- Contract ---------------------------------------------------------
    # A task's contract terms come from the Sales Order of its project. The
    # lookup lives here rather than on the Agreement, which reads it through
    # infinity.technical.report._find_sale_order().

    def _infinity_sale_order(self):
        """The Sales Order behind this task's project, for this task's
        customer.

        The task, its project and the order all have to be for the same
        customer. A task raised for somebody else is not covered by that
        project's contract, so nothing is returned at all rather than
        somebody else's contract.

        Odoo links a project and a sale order through several different
        fields depending on which modules are installed and how the link was
        made, so try each one rather than assuming a particular setup.
        """
        self.ensure_one()
        SaleOrder = self.env['sale.order']
        project = self.project_id._origin
        partner = self.partner_id._origin
        # The one customer all three must name. Compared by company rather
        # than by the exact partner record: a task for a contact and an order
        # for the company that contact belongs to are the same customer.
        customer = partner.commercial_partner_id
        if not project or not partner or customer != project.partner_id.commercial_partner_id:
            return SaleOrder

        def theirs(order):
            """The order, but only if it is this customer's."""
            return order if order.partner_id.commercial_partner_id == customer else SaleOrder

        # a) the order points at the project. Only stored fields can be
        # searched - sale.order.project_ids, for one, is computed and not
        # stored, and searching it raises.
        for field_name in ('project_id', 'project_ids'):
            field = SaleOrder._fields.get(field_name)
            if field is None or not field.store:
                continue
            order = SaleOrder.search([
                (field_name, '=', project.id),
                ('partner_id', 'child_of', customer.id),
            ], limit=1)
            if order:
                return order

        # b) the project points at the order
        if 'sale_order_id' in project._fields and project.sale_order_id:
            order = theirs(project.sale_order_id)
            if order:
                return order

        # c) the project points at an order line
        if 'sale_line_id' in project._fields and project.sale_line_id:
            order = theirs(project.sale_line_id.order_id)
            if order:
                return order

        # d) last resort - the link field is computed and unsearchable, so
        # read it per order rather than searching on it. Bounded to this
        # customer's orders to keep it cheap.
        for field_name in ('project_id', 'project_ids'):
            if field_name not in SaleOrder._fields:
                continue
            for order in SaleOrder.search([('partner_id', 'child_of', customer.id)]):
                if project in order[field_name]:
                    return order

        return SaleOrder
