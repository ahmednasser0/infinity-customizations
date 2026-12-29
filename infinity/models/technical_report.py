import math
import unicodedata

from lxml import html as lxml_html
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import clean_context, html2plaintext



# --- Arabic and English in one printed field --------------------------------
# A report is printed left to right, and a line of Arabic laid out that way
# comes out with its words in the wrong order, or not at all where the
# font has no Arabic in it. So each paragraph is given its own direction,
# taken from its first letter the way a person reading it would: a line
# that starts in Arabic runs right to left and sits on the right, one that
# starts in English runs left to right and sits on the left, and the two
# can follow each other in the same field.

_BLOCK_TAGS = {'p', 'div', 'ul', 'ol', 'li', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
               'blockquote', 'pre', 'td', 'th'}


def _text_direction(text):
    """'rtl' or 'ltr' from the first letter of `text`, None without one."""
    for char in text or '':
        kind = unicodedata.bidirectional(char)
        if kind in ('R', 'AL'):
            return 'rtl'
        if kind == 'L':
            return 'ltr'
    return None


def _set_direction(element, direction):
    element.set('dir', direction)
    style = (element.get('style') or '').strip().rstrip(';')
    if 'text-align' not in style:
        align = 'text-align:%s' % ('right' if direction == 'rtl' else 'left')
        element.set('style', '%s; %s' % (style, align) if style else align)

class TechnicalReport(models.Model):
    _name = 'infinity.technical.report'
    # mail.thread for the chatter at the foot of the form. The spare parts
    # are the reason for it: they stay editable after the report is closed
    # out, so they are the one thing that can change afterwards, and a
    # change nobody can see afterwards is a change nobody can answer for.
    # The lines log themselves - see models/spare_parts.py.
    _inherit = ['mail.thread']
    _description = 'Technical Report'

    def _track_get_fields(self):
        from .mail_tracking import infinity_track_fields
        return infinity_track_fields(self, super()._track_get_fields())

    def _mail_track_get_field_sequence(self, fname):
        from .mail_tracking import infinity_track_sequence
        return infinity_track_sequence(super()._mail_track_get_field_sequence(fname))

    name = fields.Char(string='Name', required=True, default='Agreement')
    task_id = fields.Many2one(
        'project.task', string='Task', required=True, ondelete='cascade')
    report_type = fields.Selection([
        ('agreement', 'Agreement'),
        ('technical_report', 'Technical Report'),
    ], string='Report Type', default='agreement')

    # Archiving, so a report can be put away without being destroyed: the
    # visit it describes still happened, and a record of a visit to a
    # customer's machine is not something to throw out because a screen got
    # untidy. Deleting is available too - see the views - for the ones that
    # should never have existed.
    #
    # Anything that looks up a task's reports has to ignore this field, or
    # archiving one would read as the task having none and a second would be
    # made in its place. project_task.py does that lookup, with
    # active_test=False.
    active = fields.Boolean(string='Active', default=True, tracking=170)

    task_name = fields.Char(related='task_id.name', string='Task Name', readonly=True)

    # The customer this agreement is with: the one the selected Sales Order
    # was raised for, falling back to the task's own where no order is
    # picked yet.
    #
    # Worked out on every read rather than stored: a stored value only ever
    # changes when Odoo decides to recompute it, which is how the Agreement
    # ended up holding a customer that had since been changed elsewhere -
    # and how a single empty recompute could leave the field blank for good.
    # 'Customer Name' rather than 'Customer': task_partner_id is the
    # Customer, and two fields of one model sharing a label is what Odoo
    # warns about - a search list offered 'Customer' twice with no way to
    # tell them apart. The search view already called this one Customer
    # Name, and so does the printed report, so the name it answers to is now
    # the name it was already going by.
    agreement_partner_id = fields.Many2one(
        'res.partner', string='Customer Name',
        compute='_compute_agreement_partner')

    def _agreement_source_partner(self):
        """Whoever the contract was sold to - the order's customer, or the
        task's own where no order is picked yet.

        This is the one on the paperwork, which may be a person inside a
        company; the Customer and Contact Person fields split it up from
        here.
        """
        self.ensure_one()
        return (self.agreement_sale_order_id.partner_id
                or self.task_id.partner_id)

    @api.depends('agreement_sale_order_id', 'agreement_sale_order_id.partner_id',
                 'agreement_sale_order_id.partner_id.commercial_partner_id',
                 'task_id.partner_id', 'task_id.partner_id.commercial_partner_id')
    def _compute_agreement_partner(self):
        """A contact inside a company is shown under that company; anyone
        standing on their own is their own customer.

        commercial_partner_id is Odoo's own answer to this: the company a
        contact belongs to, or the partner itself when it belongs to none.
        """
        for record in self:
            partner = record._agreement_source_partner()
            record.agreement_partner_id = partner.commercial_partner_id or partner

    # Who to reach there - read-only as well, and live for the same reason,
    # since it comes off the same customer.
    agreement_contact_id = fields.Many2one(
        'res.partner', string='Contact Person',
        compute='_compute_agreement_contact')
    # Odoo 19 folded mobile into phone, so there is one number to show.
    agreement_phone = fields.Char(
        string='Phone / Mobile', compute='_compute_agreement_contact_details')
    agreement_email = fields.Char(
        string='Email', compute='_compute_agreement_contact_details')
    agreement_address = fields.Char(
        string='Address', compute='_compute_agreement_contact_details')

    # Every path a customer's details can reach these fields through - and
    # every one of them runs over stored relations only.
    #
    # Depending on agreement_partner_id or agreement_contact_id instead would
    # be the shorter way to say this, but both are computed and unstored:
    # Odoo cannot search them to work out which reports to refresh when a
    # partner's email changes, and says so on every write to a partner.
    # Everything that makes up "how to reach them" - the number, the address
    # and the email - each of which can change on a partner without anything
    # else about the report changing.
    _ADDRESS_LEAVES = ('phone', 'email', 'street', 'street2', 'city', 'zip',
                       'state_id', 'country_id')

    # _ADDRESS_LEAVES comes first on purpose: only the outermost loop of a
    # generator in a class body can see the class's own names.
    _CONTACT_DEPENDS = tuple(
        '%s.partner_id%s.%s' % (root, hop, leaf)
        for leaf in _ADDRESS_LEAVES
        for root in ('agreement_sale_order_id', 'task_id')
        for hop in ('', '.child_ids')
    ) + (
        'agreement_sale_order_id.partner_id',
        'agreement_sale_order_id.partner_id.child_ids',
        'agreement_sale_order_id.partner_id.is_company',
        'task_id.partner_id',
        'task_id.partner_id.child_ids',
        'task_id.partner_id.is_company',
    )

    # --- The end customer -------------------------------------------------
    # The same five answers as the customer's, about whoever the order names
    # as the End Customer. Empty where the order names none.
    #
    # The depends run over stored relations only, for the reason spelt out
    # under _CONTACT_DEPENDS: Odoo cannot search a computed unstored field
    # to work out which reports to refresh, and says so on every write.
    #
    # This block sits here, below _ADDRESS_LEAVES, and that position is the
    # whole point of it. It was written above the tuple the first time, in
    # 0.79, and the outermost loop of a generator in a class body can only
    # see names the class body has already bound - so importing the module
    # raised NameError: name '_ADDRESS_LEAVES' is not defined, and every
    # build carrying it failed. Nothing goes between these two again.
    _END_CUSTOMER_DEPENDS = tuple(
        'agreement_sale_order_id.infinity_end_customer_id%s.%s' % (hop, leaf)
        for leaf in _ADDRESS_LEAVES
        for hop in ('', '.child_ids')
    ) + (
        'agreement_sale_order_id.infinity_end_customer_id',
        'agreement_sale_order_id.infinity_end_customer_id.child_ids',
        'agreement_sale_order_id.infinity_end_customer_id.is_company',
        'agreement_sale_order_id.infinity_end_customer_id.commercial_partner_id',
    )

    agreement_end_customer_id = fields.Many2one(
        'res.partner', string='End Customer Name',
        compute='_compute_agreement_end_customer')
    agreement_end_customer_contact_id = fields.Many2one(
        'res.partner', string='End Customer Contact',
        compute='_compute_agreement_end_customer')
    agreement_end_customer_phone = fields.Char(
        string='End Customer Phone / Mobile',
        compute='_compute_agreement_end_customer')
    agreement_end_customer_email = fields.Char(
        string='End Customer Email', compute='_compute_agreement_end_customer')
    agreement_end_customer_address = fields.Char(
        string='End Customer Address', compute='_compute_agreement_end_customer')

    @api.depends(*_END_CUSTOMER_DEPENDS)
    def _compute_agreement_end_customer(self):
        """The end customer, split the way the customer above is.

        A person inside a company is shown under that company; a company
        outright stands as its own contact, falling through to the first
        contact beneath it that can actually be reached, since a company
        rarely carries a number of its own.
        """
        for record in self:
            source = record.agreement_sale_order_id.infinity_end_customer_id
            record.agreement_end_customer_id = (
                (source.commercial_partner_id or source) if source else False)

            if not source or not source.is_company:
                contact = source
            else:
                reachable = source.child_ids.filtered(
                    lambda child: child.phone or child.email)
                contact = reachable[:1] or source
            record.agreement_end_customer_contact_id = contact

            record.agreement_end_customer_phone = contact.phone if contact else False
            record.agreement_end_customer_email = contact.email if contact else False
            record.agreement_end_customer_address = (
                record._partner_address(contact)
                or record._partner_address(record.agreement_end_customer_id)
                or False)

    @api.depends(*_CONTACT_DEPENDS)
    def _compute_agreement_contact_details(self):
        """The chosen contact's number, address and email, beside their name.

        A person inside a company often carries no address of their own, so
        the company's stands in - that is where the engineer is going either
        way.
        """
        for record in self:
            contact = record.agreement_contact_id
            record.agreement_phone = contact.phone
            record.agreement_email = contact.email
            record.agreement_address = (
                record._partner_address(contact)
                or record._partner_address(record.agreement_partner_id))

    def _partner_address(self, partner):
        """One line of address, built from the parts that are filled in.

        Written out here rather than taken from res.partner.contact_address:
        that field is computed and unstored, and depending on one of those is
        what had Odoo warning on every write to a partner.
        """
        if not partner:
            return ''
        parts = [
            partner.street,
            partner.street2,
            partner.city,
            partner.state_id.name,
            partner.zip,
            partner.country_id.name,
        ]
        return ', '.join(part.strip() for part in parts if part and part.strip())

    @api.depends(*_CONTACT_DEPENDS)
    def _compute_agreement_contact(self):
        """The person to reach at the customer.

        Where the contract names a person - on their own, or as a contact
        inside a company - that person is who you call, so they stay here
        while the company goes in the Customer field beside them. A person
        standing alone is simply shown in both.

        Where the contract names a company outright there is no person to
        take, so it stands as its own contact - falling through to the first
        contact beneath it that can actually be reached, since a company
        rarely carries a number of its own.
        """
        for record in self:
            partner = record._agreement_source_partner()
            if partner and not partner.is_company:
                record.agreement_contact_id = partner
                continue

            contact = partner
            if partner and not (partner.phone or partner.email):
                reachable = partner.child_ids.filtered(
                    lambda child: child.phone or child.email)
                contact = reachable[:1] or partner
            record.agreement_contact_id = contact

    # Technical Report - the current task's own data
    task_project_id = fields.Many2one(
        related='task_id.project_id', string='Project', readonly=True)
    task_partner_id = fields.Many2one(
        related='task_id.partner_id', string='Customer', readonly=True)
    task_stage_id = fields.Many2one(
        related='task_id.stage_id', string='Stage', readonly=True)
    task_visit_type = fields.Selection(
        related='task_id.visit_type', string='Visit Type', readonly=True)
    task_date_deadline = fields.Datetime(
        related='task_id.date_deadline', string='Deadline', readonly=True)
    task_user_ids = fields.Many2many(
        related='task_id.user_ids', string='Actual Engineer', readonly=True)
    task_pre_dispatch_ids = fields.Many2many(
        related='task_id.pre_dispatch_ids', string='Planned Engineer', readonly=True)
    task_hard_dispatch_id = fields.Many2one(
        related='task_id.hard_dispatch_id', string='Dispatcher', readonly=True)
    task_description = fields.Html(
        related='task_id.description', string='Description', readonly=True)
    task_create_date = fields.Datetime(
        related='task_id.create_date', string='Task Created On', readonly=True)

    # --- Technical Report -------------------------------------------------
    # The engineer who actually went, straight off the task and not to be
    # edited here. The ID field shows the engineer's own Actual Engineer ID
    # rather than their name - the view passes show_actual_engineer_id for
    # that (see hr_employee.py).
    task_actual_engineer_id_code = fields.Many2one(
        related='task_id.actual_engineer_id_code',
        string='Actual Engineer ID', readonly=True)

    # Whoever went along with them.
    task_fse_accompany_ids = fields.Many2many(
        related='task_id.fse_accompany_ids',
        string='FSE Accompany', readonly=True)

    task_no = fields.Integer(
        string='Task No', compute='_compute_task_no',
        help='1 for a task in its own right; a sub-task counts on from its '
             'parent in the order the sub-tasks were added.')

    @api.depends('task_id', 'task_id.parent_id', 'task_id.parent_id.child_ids')
    def _compute_task_no(self):
        """Where this task sits under its parent: the parent itself is 1, its
        first sub-task 2, the next 3, and so on."""
        for record in self:
            task = record.task_id
            parent = task.parent_id
            if not task or not parent:
                record.task_no = 1
                continue
            siblings = parent.child_ids.sorted(key=lambda child: child.id or 0)
            ordinal = (
                list(siblings).index(task) + 1 if task in siblings
                else len(siblings) + 1)
            record.task_no = ordinal + 1

    # When the visit happened. The task's creation date is the day the task
    # was drawn up, which is not the same day, so the report carries a date of
    # its own for the engineer to set.
    report_date = fields.Date(
        string='Date', default=fields.Date.context_today, tracking=10)

    # The day this visit counts as having happened. The engineer's own date
    # where there is one, and the day the task was raised otherwise - which
    # is what reports written before that field existed have to fall back
    # on. Stored because the visit history searches and sorts on it.
    visit_date = fields.Date(
        string='Visit Date', compute='_compute_visit_date', store=True)

    @api.depends('report_date', 'task_id.create_date')
    def _compute_visit_date(self):
        for record in self:
            created = record.task_id.create_date
            record.visit_date = (
                record.report_date or (created and created.date()) or False)

    # Typed on the task, read here: one visit, one order number, wherever it
    # is looked at.
    work_order_no = fields.Char(
        related='task_id.work_order_no', string='Work Order No', readonly=True)

    # How the visit ended. Two states, so one field rather than two boxes
    # that could both be ticked at once.
    task_status = fields.Selection([
        ('done', 'Done'),
        ('in_complete', 'In Complete'),
    ], string='Task Status', tracking=20)

    # --- When the visit began, and when it was closed out ------------------
    # Both are stamped by code and never typed. readonly is set here as well
    # as on the form on purpose: the attribute on the view only stops the
    # box on screen, this stops anything else that would write a time by
    # hand. A time somebody can edit is not a measurement, it is a claim.
    visit_start = fields.Datetime(string='Visit Start', readonly=True, copy=False, tracking=30)
    visit_end = fields.Datetime(string='Visit End', readonly=True, copy=False, tracking=40)

    # What the form reads to grey itself out. A plain stored boolean, not a
    # computed one, and that is the whole point: a computed field would be
    # worked out again in the browser the instant somebody picked a status,
    # so the counters and the diagnosis would grey out underneath an
    # engineer who had not written them yet. This one is only ever set on
    # the way through write(), so the form locks when the report is saved
    # with a status - not while it is still being filled in.
    visit_closed = fields.Boolean(string='Closed Out', readonly=True, copy=False)

    # A Technical Report Administrator edits a report in full: closed out or not,
    # with spare parts on a confirmed order or a validated transfer, and the
    # two stamped times as well. Everyone else is locked out once the report
    # is closed out - see infinity_report_locked below.
    infinity_report_admin = fields.Boolean(
        string='Technical Report Administrator', compute='_compute_infinity_report_admin')

    @api.depends_context('uid')
    def _compute_infinity_report_admin(self):
        self.infinity_report_admin = self._infinity_is_report_admin()

    @api.model
    def _infinity_is_report_admin(self):
        """The admin of the Technical Report: a member of the Technical
        Report Administrator group - and only that. Being a Project
        Administrator does not make one: Odoo hands that out with other
        apps' admin rights as well, so it is no list anybody chose."""
        return self.env.su or self.env.user.has_group(
            'infinity.group_technical_report_admin')

    # --- The two buttons are the dispatcher's -------------------------------
    # Set to Quotation and Issue Contract Materials are for the task's
    # Dispatcher and the Technical Report Administrator, before the
    # close-out as well as after. Everyone else fills the report in, and the
    # spare parts they ask for still reach an open quotation or transfer on
    # their own - it is only raising one that is the dispatcher's.
    # Printing stays open to everyone.
    infinity_buttons_locked = fields.Boolean(
        string='Buttons Locked', compute='_compute_infinity_buttons_locked')

    @api.depends('task_id.hard_dispatch_id')
    @api.depends_context('uid')
    def _compute_infinity_buttons_locked(self):
        admin = self._infinity_is_report_admin()
        for report in self:
            report.infinity_buttons_locked = bool(
                not admin and not report._infinity_is_dispatcher())

    def _infinity_is_actual(self):
        """Whether the current user is an Actual Engineer of this report's
        task: they fill its report in as any engineer does, whatever their
        role."""
        self.ensure_one()
        return self.env.user in self.task_id.sudo().user_ids

    def _infinity_is_dispatcher(self):
        """Whether the current user is the Dispatcher set on this report's
        task. A Dispatcher sees every task's report, and acts only on the
        reports of the tasks they dispatch."""
        self.ensure_one()
        return self.task_id.sudo().hard_dispatch_id.user_id == self.env.user

    # The two spare part tables after the close-out:
    #   Spare Parts Requested  still open to a User - parts go on being
    #                          asked for once the visit is written up
    #   Spare Parts Installed  the Dispatcher's and the Administrator's
    # Before it, whoever fills the report in fills both. And a Dispatcher
    # changes neither on a task they are not the Dispatcher of.
    infinity_spares_locked = fields.Boolean(
        string='Spare Parts Installed Locked',
        compute='_compute_infinity_spares_locked')
    infinity_requested_locked = fields.Boolean(
        string='Spare Parts Requested Locked',
        compute='_compute_infinity_spares_locked')

    @api.depends('visit_closed', 'task_id.hard_dispatch_id', 'task_id.user_ids')
    @api.depends_context('uid')
    def _compute_infinity_spares_locked(self):
        admin = self._infinity_is_report_admin()
        dispatcher = self.env.user._infinity_role() == 'dispatcher'
        for report in self:
            own = report._infinity_is_dispatcher()
            # a Dispatcher who is the task's engineer is one like any other
            other_dispatcher = dispatcher and not own and not report._infinity_is_actual()
            report.infinity_requested_locked = bool(not admin and other_dispatcher)
            report.infinity_spares_locked = bool(not admin and not own and (
                report.visit_closed or other_dispatcher))

    def _infinity_refuse_locked_button(self):
        locked = self.filtered('infinity_buttons_locked')
        if locked:
            raise UserError(_(
                'Only the Dispatcher of the task or a Technical Report '
                'Administrator can do this.'))

    # --- Once closed out, the report is the Technical Report Administrator's -------
    # A Technical Report is filled in by whoever is on the visit, up to the
    # save that gives it Done or In Complete - the Task Status is required,
    # so that is its first save. From then on it is read-only to them,
    # every field of it but the two spare part tables, and only a Project
    # Administrator can change the rest. The buttons still work for everyone:
    # asking for a quotation, issuing materials, printing are not edits of
    # the report, and neither is what code writes as the visit goes on.
    #
    # Every field on the form is given the lock as it is built, rather than
    # each one by hand in the XML: a field added to the form later is then
    # locked with the rest, instead of being the one left open.

    infinity_report_locked = fields.Boolean(
        string='Locked', compute='_compute_infinity_report_locked')

    @api.depends('visit_closed', 'task_id.hard_dispatch_id', 'task_id.user_ids')
    @api.depends_context('uid')
    def _compute_infinity_report_locked(self):
        admin = self._infinity_is_report_admin()
        dispatcher = self.env.user._infinity_role() == 'dispatcher'
        for report in self:
            report.infinity_report_locked = bool(not admin and (
                report.visit_closed
                # a Dispatcher fills in the reports of the tasks they
                # dispatch, and of those they are the engineer of
                or (dispatcher and not report._infinity_is_dispatcher()
                    and not report._infinity_is_actual())))

    # The two spare part tables have a lock of their own: after the
    # close-out they stay open to a Dispatcher and an Administrator - parts
    # are still being asked for and fitted once the visit's account is
    # written - and close to a User with the rest. Each requested line keeps
    # its own lock all the same: one on a confirmed order or a validated
    # transfer cannot be changed.
    _INFINITY_OPEN_AFTER_CLOSE = {'spare_requested_ids', 'spare_installed_ids'}
    _INFINITY_LOCK_EXEMPT = {'infinity_report_locked', 'infinity_report_admin',
                             'infinity_buttons_locked', 'infinity_spares_locked',
                             'infinity_requested_locked', 'visit_closed'}

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        report_form = self.env.ref(
            'infinity.infinity_technical_report_view_form_technical_report',
            raise_if_not_found=False)
        if view_type != 'form' or not report_form or view.id != report_form.id:
            return arch, view
        for node in arch.xpath('//field[not(ancestor::field)]'):
            if node.get('name') in self._INFINITY_LOCK_EXEMPT:
                continue
            current = (node.get('readonly') or '').strip()
            if current in ('1', 'True', 'true'):
                continue
            # the spare part tables have a lock each of their own
            lock = {
                'spare_requested_ids': 'infinity_requested_locked',
                'spare_installed_ids': 'infinity_spares_locked',
            }.get(node.get('name'), 'infinity_report_locked')
            node.set('readonly', '(%s) or %s' % (current, lock) if current else lock)
        return arch, view

    def _infinity_refuse_report_edit(self):
        """No saving a Technical Report the user's role keeps them out of -
        closed out, or a task they are not the Dispatcher of - for a save
        that does not come through the form."""
        locked = self.filtered(
            lambda report: report.report_type == 'technical_report'
            and report.infinity_report_locked)
        if not locked:
            return
        if not locked[0].visit_closed:
            raise UserError(_(
                'You are not the Dispatcher of this task, so you can see its '
                'Technical Report but not change it.'))
        raise UserError(_(
            'This Technical Report was closed out as %(status)s and can '
            'no longer be edited. Ask a Technical Report Administrator to change it.',
            status=dict(self._fields['task_status']._description_selection(
                self.env)).get(locked[0].task_status, '')))

    def _infinity_refuse_spares_edit(self, names):
        reports = self.filtered(lambda report: report.report_type == 'technical_report')
        if 'spare_requested_ids' in names and reports.filtered('infinity_requested_locked'):
            raise UserError(_(
                'You are not the Dispatcher of this task, so you cannot change '
                'its Spare Parts Requested.'))
        if 'spare_installed_ids' in names and reports.filtered('infinity_spares_locked'):
            raise UserError(_(
                'Only the Dispatcher of the task or an Administrator can change '
                'the Spare Parts Installed once the report is closed out.'))

    def web_save(self, vals, specification, next_id=None):
        if set(vals) - self._INFINITY_OPEN_AFTER_CLOSE:
            self._infinity_refuse_report_edit()
        if set(vals) & self._INFINITY_OPEN_AFTER_CLOSE:
            self._infinity_refuse_spares_edit(set(vals))
        return super().web_save(vals, specification, next_id=next_id)

    def web_save_multi(self, vals_list, specification):
        if any(set(vals) - self._INFINITY_OPEN_AFTER_CLOSE for vals in vals_list):
            self._infinity_refuse_report_edit()
        for vals in vals_list:
            if set(vals) & self._INFINITY_OPEN_AFTER_CLOSE:
                self._infinity_refuse_spares_edit(set(vals))
        return super().web_save_multi(vals_list, specification)

    def write(self, vals):
        """Close the visit out the first time a Task Status is given.

        "As soon as I put a value in Task Status" - so the stamp is the
        moment the visit was first closed out, with whichever of the two
        answers it was closed out with. Correcting Done to In Complete an
        hour later does not move it: the visit did not end twice. Clearing
        the status does not clear it either, for the same reason.
        """
        untracked = self._infinity_untracked_before(vals)
        if not vals.get('task_status'):
            result = super().write(vals)
            self._infinity_log_untracked(untracked)
            return result

        unstamped = self.filtered(lambda report: not report.visit_end)
        result = super().write(vals)
        if unstamped:
            super(TechnicalReport, unstamped).write({
                'visit_end': fields.Datetime.now(),
            })
        # Set every time rather than only for the unstamped: a report closed
        # out before this field existed has a status and no flag, and the
        # first save after the upgrade should settle that too.
        super(TechnicalReport, self.filtered(
            lambda report: not report.visit_closed)).write({'visit_closed': True})
        # Done or In Complete, the visit is over: whatever timer is still
        # running on its task stops, and the time goes onto the timesheet.
        self._infinity_stop_task_timers()
        self._infinity_log_untracked(untracked)
        return result

    # --- The chatter: everything done on the report -------------------------
    # The fields a person fills in are tracked by Odoo itself (tracking= on
    # each), and the spare parts log themselves (spare_parts.py). What
    # Odoo's tracking cannot show - rich text and pictures - is written out
    # here: the Technical Diagnosis as it now reads, and whether a signature
    # was given, changed or taken away. And each button says what it did.

    _INFINITY_UNTRACKED = ('technical_diagnosis', 'fse_signature', 'customer_signature')

    def _infinity_untracked_before(self, vals):
        """{report id: {field: value as it was}} for the untracked fields
        this write touches."""
        names = [name for name in self._INFINITY_UNTRACKED if name in vals]
        if not names:
            return {}
        return {report.id: {name: report[name] for name in names}
                for report in self}

    def _infinity_log_untracked(self, before):
        for report in self:
            old = before.get(report.id)
            if not old:
                continue
            rows = []
            if 'technical_diagnosis' in old and (
                    html2plaintext(old['technical_diagnosis'] or '').strip()
                    != html2plaintext(report.technical_diagnosis or '').strip()):
                text = html2plaintext(report.technical_diagnosis or '').strip()
                rows.append(Markup('<li>%s</li>') % (
                    _('Technical Diagnosis changed to: %s', text) if text
                    else _('Technical Diagnosis cleared')))
            for name in ('fse_signature', 'customer_signature'):
                if name not in old or old[name] == report[name]:
                    continue
                label = report._fields[name].string
                rows.append(Markup('<li>%s</li>') % (
                    _('%s given', label) if report[name] and not old[name]
                    else _('%s changed', label) if report[name]
                    else _('%s removed', label)))
            if rows:
                report._infinity_post(Markup('<ul>%s</ul>') % Markup('').join(rows))

    def _infinity_log_action(self, message):
        for report in self:
            report._infinity_post(message)

    def _infinity_post(self, body):
        """Post on the chatter as superuser, under the name of whoever did
        it: posting asks for the right to change the record, and somebody
        printing a report they may only read is still to be seen doing so."""
        self.ensure_one()
        self.sudo().message_post(
            body=body, author_id=self.env.user.partner_id.id,
            message_type='comment', subtype_xmlid='mail.mt_note')

    @api.onchange('task_status')
    def _onchange_task_status_started(self):
        """Warn - and only warn - when a visit is closed out that was never
        started. Without Start pressed on the task no time was measured and
        Visit Start is empty, so the visit has no time to log. The save
        still goes through: the account of the visit is worth keeping
        either way."""
        if (self.report_type == 'technical_report' and self.task_status
                and not self.visit_start):
            return {'warning': {
                'title': _('The task was not started'),
                'message': _(
                    'Start was never pressed on this task, so no time has '
                    'been measured for the visit and none will be logged '
                    'for the Actual Engineer. Press Start on the task to '
                    'record the visit time. You can still save the report.'),
            }}

    # --- The task's timer, stopped with the visit ---------------------------
    # The timer belongs to Enterprise (timer, timesheet_grid), whose code
    # this module cannot read, so its stop button is not called from here:
    # that button opens a dialog to confirm the time, and a dialog is no use
    # inside a save. The timer records themselves are what is read - when
    # each one started, and when it was paused - and the time they measured
    # is logged the way the stop button would, rounded by the Timesheets
    # settings - under the task's Actual Engineers, the people the visit
    # was made by, whoever pressed Start.
    #
    # Every running timer on the task is stopped, whoever started it: the
    # visit is over for all of them. A timer can run on the task itself, or
    # on one of its timesheet lines; the second has its time added to the
    # line it ran on where that line is the engineer's, and every other gets
    # a new line.

    def _infinity_stop_task_timers(self):
        if 'timer.timer' not in self.env:
            return
        Timer = self.env['timer.timer'].sudo()
        # read by name from a model this module cannot see the code of: a
        # timer that does not have them is left alone, not failed on
        if not {'timer_start', 'timer_pause', 'res_model', 'res_id',
                'user_id'} <= set(Timer._fields):
            return
        for report in self:
            task = report.task_id.sudo()
            if not task:
                continue
            line_ids = task.timesheet_ids.ids
            timers = Timer.search([
                ('timer_start', '!=', False),
                '|',
                '&', ('res_model', '=', 'project.task'), ('res_id', '=', task.id),
                '&', ('res_model', '=', 'account.analytic.line'), ('res_id', 'in', line_ids),
            ])
            logged = []
            for timer in timers:
                user = timer.user_id
                try:
                    with self.env.cr.savepoint():
                        hours, employee = report._infinity_log_timer(timer, task)
                        timer.unlink()
                except (UserError, ValidationError) as error:
                    # Left running, so the time is not lost: whoever ran it
                    # stops it by hand once the reason below is dealt with.
                    logged.append((user, None, None, str(error)))
                    continue
                logged.append((user, hours, employee, None))
            if logged:
                note = report._infinity_timer_note(logged)
                task.message_post(body=note)
                report._infinity_post(note)

    def _infinity_log_timer(self, timer, task):
        """Put the time `timer` measured onto `task`'s timesheet, once for
        each of the task's Actual Engineers - the people who made the visit,
        whoever pressed Start. A task with no Actual Engineer logs it under
        whoever ran the timer instead.

        Returns the hours logged and the employees they were logged under.
        """
        hours = self._infinity_timer_hours(timer, task)
        Employee = self.env['hr.employee'].sudo()
        employees = task._infinity_engineers() or (
            Employee.search([('user_id', '=', timer.user_id.id),
                             ('company_id', '=', task.company_id.id)], limit=1)
            or Employee.search([('user_id', '=', timer.user_id.id)], limit=1))
        if not employees:
            raise UserError(_(
                'The task has no Actual Engineer, and %s has no employee to '
                'log the time under.', timer.user_id.name))
        if not hours:
            return hours, employees
        Line = self.env['account.analytic.line'].sudo()
        pending = employees
        if timer.res_model == 'account.analytic.line':
            # a timer run on one of the task's lines: added to that line
            # where it is one of the engineers' own
            line = Line.browse(timer.res_id).exists()
            if line and line.employee_id in pending:
                line.unit_amount += hours
                pending -= line.employee_id
        status = dict(self._fields['task_status']._description_selection(self.env))
        Line.create([{
            'task_id': task.id,
            'project_id': task.project_id.id,
            'employee_id': employee.id,
            'unit_amount': hours,
            'date': fields.Date.context_today(self),
            'name': _('%(report)s: %(status)s',
                      report=self.serial_number or self.name or _('Technical Report'),
                      status=status.get(self.task_status, '')),
        } for employee in pending])
        return hours, employees

    def _infinity_timer_hours(self, timer, task):
        """The hours a timer measured, rounded as the stop button rounds."""
        now = fields.Datetime.now()
        start = timer.timer_start
        if timer.timer_pause:
            # the time it has been paused for does not count
            start += now - timer.timer_pause
        minutes = max((now - start).total_seconds() / 60, 0)
        if hasattr(task, '_get_rounded_hours'):
            return task._get_rounded_hours(minutes)
        params = self.env['ir.config_parameter'].sudo()
        minimum = int(params.get_param('timesheet_grid.timesheet_min_duration', 0) or 0)
        rounding = int(params.get_param('timesheet_grid.timesheet_rounding', 0) or 0)
        minutes = max(minimum, minutes)
        if rounding and minutes % rounding:
            minutes = math.ceil(minutes / rounding) * rounding
        return minutes / 60

    def _infinity_timer_note(self, logged):
        """What the task's chatter is told about the timers stopped."""
        rows = []
        for user, hours, employee, problem in logged:
            if problem:
                rows.append(Markup('<li>%s</li>') % _(
                    "%(user)s's timer is still running - its time could not "
                    "be logged: %(problem)s", user=user.name, problem=problem))
            else:
                rows.append(Markup('<li>%s</li>') % _(
                    "%(user)s's timer stopped: %(time)s logged for %(employee)s",
                    user=user.name, employee=', '.join(employee.mapped('name')),
                    time='%d:%02d' % divmod(round(hours * 60), 60)))
        status = dict(self._fields['task_status']._description_selection(self.env))
        return Markup('<p>%s</p><ul>%s</ul>') % (
            _('Technical Report %(report)s was closed out as %(status)s:',
              report=self.serial_number or self.name or '',
              status=status.get(self.task_status, '')),
            Markup('').join(rows))

    # --- Serial Number ----------------------------------------------------
    # One running number per engineer - their name and how many reports they
    # have to their name this year, as Ahmad-000001 - starting again at 1
    # each new year. Only Technical Reports take one: the count is meant to
    # be the engineer's work, not every record the task carries.
    serial_number = fields.Char(
        string='Serial Number (S.N.)', compute='_compute_serial_number',
        store=True, readonly=True, copy=False, tracking=180)
    # What the number was issued against. Kept so a number is never reissued
    # to the same engineer, and so next year's counting knows where to start.
    serial_engineer_id = fields.Many2one(
        'hr.employee', string='S.N. Engineer',
        compute='_compute_serial_number', store=True, readonly=True, copy=False)
    serial_year = fields.Integer(
        string='S.N. Year', compute='_compute_serial_number',
        store=True, readonly=True, copy=False)
    serial_counter = fields.Integer(
        string='S.N. Counter', compute='_compute_serial_number',
        store=True, readonly=True, copy=False)

    @api.depends('report_type', 'task_id.user_ids', 'report_date')
    def _compute_serial_number(self):
        """Hand out a number the first time this report has an engineer, and
        again if it changes hands or the year moves - never otherwise.

        The year is the report's own date, not today's: a report written up
        for last December belongs to last December's count, and moving a
        report into a new year starts it at 1 there while carrying on from
        where that year's count had got to.

        A number already issued for the right engineer in the right year is
        a number somebody has written down, so it is kept. Where there is
        nothing to issue against, what the record already holds is written
        straight back.
        """
        issued_this_batch = {}
        for record in self:
            # the first Actual Engineer - see project.task._infinity_engineers
            engineer = (record.task_id._infinity_engineers()[:1]
                        if record.task_id else self.env['hr.employee'])
            year = (record.report_date
                    or fields.Date.context_today(record)).year
            keep = (
                record.report_type != 'technical_report'
                or not engineer
                or (record.serial_number
                    and record.serial_engineer_id == engineer
                    and record.serial_year == year)
                # A report closed out keeps its number, whatever happens to
                # the task after. Since 1.27 the engineer is read from a
                # different field, and the tasks made before were left as
                # they were: without this, touching one of them would hand
                # its report a second number.
                or (record.serial_number and record.visit_closed)
            )
            if keep:
                record.serial_number = record.serial_number
                record.serial_engineer_id = record.serial_engineer_id
                record.serial_year = record.serial_year
                record.serial_counter = record.serial_counter
                continue

            key = (engineer.id, year)
            counter = issued_this_batch.get(key)
            if counter is None:
                counter = record._last_serial_counter(engineer, year)
            counter += 1
            issued_this_batch[key] = counter

            record.serial_counter = counter
            record.serial_year = year
            record.serial_engineer_id = engineer
            record.serial_number = '%s-%s-%06d' % (
                (engineer.name or '').strip(), year, counter)

    # --- Visits -----------------------------------------------------------
    visit_over_display = fields.Char(
        related='task_id.visit_over_display',
        string='Visits Over the Allowance', readonly=True)
    visit_count = fields.Char(
        string='Visit Count', compute='_compute_visit_count',
        help='Visits of this task\'s type already spent, out of what the '
             'contract allows.')

    @api.depends('task_id.visit_type', 'task_id.project_id', 'task_id.partner_id')
    def _compute_visit_count(self):
        """Spent out of allowed, counted and worded exactly as the task's own
        visit button words it.

        The task owns this arithmetic - which visits count, and how many the
        contract on the Sales Order allows - so it is asked rather than
        repeated here, and the two can never drift apart.
        """
        for record in self:
            task = record.task_id
            if not task:
                record.visit_count = ''
                continue

            allowed, unlimited = task._visit_allowance()
            used = len(task._visit_siblings())

            if unlimited:
                record.visit_count = _('%s / Unlimited', used)
            elif allowed:
                record.visit_count = '%s / %s' % (used, allowed)
            else:
                # nothing to count against - no contract behind the task, or
                # none covering this kind of visit
                record.visit_count = str(used)

    # --- The machine, and what it read -----------------------------------
    # The serial is found, not typed: the orders behind this report's task
    # name the machine, and the contract on the order is where that number is
    # kept up to date. The rest is what the engineer standing in front of it
    # writes down.
    machine_serial_number = fields.Char(
        string='Printing Serial Number',
        compute='_compute_machine_serial_number', store=True,
        readonly=True, index=True, tracking=80)
    # Offered, not dictated. The contract's IT serial is put here when the
    # report is opened and there is nothing in it yet, and from then on it
    # belongs to the engineer standing in front of the machine - they can
    # read the sticker, and the contract may never have been told it.
    #
    # Deliberately not a computed field, which is how the printing serial
    # does it. A stored compute that left a typed value alone would have to
    # read the field inside its own compute method to know there was one,
    # and Odoo recomputes by marking the field unknown first - so that read
    # is a recursion, not an answer. Filling it in from outside the compute
    # has no such problem.
    it_serial_number = fields.Text(string='IT Serial Number', tracking=70)

    # The order's own serial has to be watched, not just which order it is:
    # the number is filled in later, when the machine goes out on a
    # delivery, and a report that only watched the link would keep the blank
    # it was created with.
    @api.depends('agreement_sale_order_id',
                 'agreement_sale_order_id.service_contract_machine_serial_number',
                 'agreement_sale_order_id.service_contract_id.machine_serial_number',
                 'task_id', 'task_id.project_id', 'task_id.partner_id')
    def _compute_machine_serial_number(self):
        for record in self:
            record.machine_serial_number = record._machine_serial() or False

    def _infinity_fill_it_serial(self):
        """Put the contract's IT serial on reports that have none.

        Only the empty ones: a number somebody typed is the number somebody
        read off the machine, and the contract is the less reliable of the
        two about a sticker.
        """
        for record in self.filtered(lambda report: not report.it_serial_number):
            serial = record._it_serial()
            if serial:
                record.it_serial_number = serial

    # Read off the product the machine is, not typed on the report. One
    # machine model is one machine model however many visits it has had, so
    # it is answered once on the product and read everywhere else.
    #
    # Not stored: a stored compute would write over whatever was typed into
    # these before today, and what was typed is somebody's work. Unstored,
    # the old columns simply stop being read - the words are still in the
    # database if they are ever wanted back.
    # Filled in from the kit's Engine, typed where there is no kit, and
    # Text because a machine takes more than one line to describe. Stored
    # and editable: what an engineer corrects here is what the printed
    # report carries, so it has to be kept.
    machine_model = fields.Text(
        string='Machine Model', compute='_compute_machine_details',
        store=True, readonly=False, tracking=90)
    manufacturer = fields.Text(
        string='Manufacturer', compute='_compute_machine_details',
        store=True, readonly=False, tracking=100)

    # Whether the machine answered for each of the two above, which is
    # what decides whether it is the engineer's to write. An answer that
    # exists is the product's one answer and the form closes over it;
    # where there is none - no kit, no Engine, or an Engine whose own
    # Machine page was never filled in - the engineer answers, and the
    # field stays open.
    #
    # One flag each rather than one for both, because an Engine can carry
    # a model and no make. Closing the empty one beside it would be
    # closing a question nobody has answered.
    #
    # Assigned on every path, unlike the two fields themselves: those are
    # left alone where there is no answer, so a recompute cannot wipe what
    # somebody typed - which is exactly why the flags cannot be read off
    # whether the fields are filled in.
    machine_model_from_kit = fields.Boolean(
        string='Machine Model Answered by the Kit',
        compute='_compute_machine_details', store=True)
    manufacturer_from_kit = fields.Boolean(
        string='Manufacturer Answered by the Kit',
        compute='_compute_machine_details', store=True)

    def _machine_product(self):
        """The product the machine on this report is.

        The order's own lot first - that is the machine that actually went
        out. Where there is no order, or none was chosen on its line, the
        serial on the report names a lot of its own, which is how a report
        under a contract that predates the kit still knows its machine.
        """
        self.ensure_one()
        order = self._agreement_order() or self._find_sale_order()
        product = order.machine_lot_id.product_id if order else False
        if product:
            return product
        serial = (self.machine_serial_number or '').strip()
        if not serial:
            return self.env['product.product']
        lot = self.env['stock.lot'].search([('name', '=', serial)], limit=1)
        return lot.product_id

    @api.depends('task_id', 'agreement_sale_order_id', 'machine_serial_number',
                 'task_id.technical_report_ids.agreement_sale_order_id',
                 'agreement_sale_order_id.machine_lot_id')
    def _compute_machine_details(self):
        """Answer from the machine, or leave the answer alone.

        The machine is the component ticked Engine on a Sales Kit's Bill
        of Materials, or a product that is itself ticked Engine on one -
        see product.product._infinity_machine_product. What it carries is
        written here and closed; what it does not carry is left exactly as
        it is, so the engineer's own words stay and a recompute does not
        wipe them on the way past.
        """
        for record in self:
            product = record._machine_product()
            machine = (product._infinity_machine_product() if product
                       else product)
            # An empty recordset answers False to both, which is the right
            # answer: nothing has been said about this machine.
            model = machine.infinity_machine_model or False
            make = machine.infinity_manufacturer or False
            record.machine_model_from_kit = bool(model)
            record.manufacturer_from_kit = bool(make)
            # Each written only where there is something to write.
            if model:
                record.machine_model = model
            if make:
                record.manufacturer = make

    # All four are read off a meter that does not always land on a whole
    # number, so they are kept to two places rather than rounded on entry.
    service_counter = fields.Float(string='Service Counter', digits=(16, 2), tracking=110)
    total_counter = fields.Float(string='Total Counter', digits=(16, 2), tracking=120)
    color_counter = fields.Float(string='Color', digits=(16, 2), tracking=130)
    black_counter = fields.Float(string='Black', digits=(16, 2), tracking=140)

    def action_print_technical_report(self):
        """Open the printed report.

        The action is looked up here, when the button is pressed, rather than
        named in the view as %(...)d - that form is resolved while the view
        loads, so the report file would have to be loaded first or the whole
        module fails to install.
        """
        self.ensure_one()
        # The button that calls this is hidden until there is a Task Status,
        # so in ordinary use this never fires. It is here for the ways in
        # that a hidden button does not cover - a call from elsewhere, or a
        # binding still sitting in a database that has not had this version
        # yet. "Print only once the visit has an outcome" is meant to be
        # true of the report, not just of one button.
        if not self.task_status:
            raise UserError(_(
                'This Technical Report has no Task Status yet. Say whether '
                'the visit was Done or In Complete, and it can be printed.'))
        # printed from a list the report was never opened from, so the
        # serial is worked out again here too
        self._compute_machine_serial_number()
        self._infinity_log_action(_('Technical Report printed.'))
        return self.env.ref(
            'infinity.action_report_technical_report').report_action(self)

    # --- The parts asked for, turned into a quotation ---------------------
    # One open quotation is shared by every visit to the same project for
    # the same customer. A part asked for on any of those visits goes on
    # it while it is still a quotation; once it has been confirmed the next
    # part asked for starts a new one, and the visits share that instead.
    #
    # sale_quotation_id is no longer which quotation is open - that is
    # looked up, see _infinity_open_quotation - but the last one this
    # report put parts on. It is the report's memory that its button has
    # been pressed: until then nothing on it is quoted by itself.
    sale_quotation_id = fields.Many2one(
        'sale.order', string='Quotation', readonly=True, copy=False)

    # The trail this report has left on the Sales side, in two halves: what
    # is still being asked for, and what somebody has actually agreed to.
    #
    # Worked out from the parts rather than read off the order's
    # infinity_technical_report_id. That field names the visit that raised
    # an order, and an order shared by several visits carries parts from
    # all of them - so each of those reports lists it, not only the first.
    #
    # A cancelled order is in neither box. It is not being asked for any
    # more and it was never agreed to, so it belongs under neither heading.
    sale_quotation_ids = fields.Many2many(
        'sale.order', string='Quotations', compute='_compute_sale_orders')
    # Labelled apart from agreement_sale_order_id, which is the one order
    # this report reads its contract from. Two fields of one model sharing
    # a label is what Odoo warns about. The form shows this one as Sales
    # Orders, where it is the only one of its kind on screen.
    sale_order_ids = fields.Many2many(
        'sale.order', string='Sales Orders From This Report',
        compute='_compute_sale_orders')

    def _infinity_orders(self):
        """Every order carrying one of this report's parts, or raised by it."""
        self.ensure_one()
        SaleOrder = self.env['sale.order']
        ids = [line._origin.id for line in self.spare_requested_ids
               if line._origin.id]
        orders = SaleOrder
        if ids:
            orders = self.env['sale.order.line'].search(
                [('infinity_spare_line_id', 'in', ids)]).order_id
        if self._origin.id:
            orders |= SaleOrder.search(
                [('infinity_technical_report_id', '=', self._origin.id)])
        return orders

    def _compute_sale_orders(self):
        for record in self:
            orders = record._infinity_orders()
            record.sale_quotation_ids = orders.filtered(
                lambda order: order.state in ('draft', 'sent'))
            record.sale_order_ids = orders.filtered(
                lambda order: order.state == 'sale')

    def action_open_quotations(self):
        """Every order carrying this report's parts, in whatever state.

        Including the cancelled ones, which neither box on the form shows.
        """
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Quotations and Orders'),
            'res_model': 'sale.order',
            'domain': [('id', 'in', self._infinity_orders().ids)],
            'view_mode': 'list,form',
            'context': {'create': False},
        }

    def action_set_to_quotation(self):
        """Quote the Spare Parts Requested, for this customer and project.

        Onto the quotation already open for this project and customer,
        whichever visit raised it, and onto a new one only where there is
        none. A part already on a quotation or an order is not quoted
        again, so pressing twice opens what the first press made.

        Nothing is quoted where nothing was asked for: the button is left to
        do nothing rather than complain, which is what was asked for.
        """
        self._infinity_refuse_locked_button()
        self.ensure_one()
        lines = self._quotable_lines()
        if lines:
            if self._infinity_open_quotation():
                self._infinity_quote_lines(lines)
            else:
                self._infinity_quote_new(lines)
        target = self._infinity_open_quotation() or self.sale_quotation_id
        self._infinity_log_action(
            _('Set to Quotation: %(count)s part(s) quoted on %(order)s.',
              count=len(lines), order=target.name) if lines and target
            else _('Set to Quotation pressed: nothing new to quote.'))
        return self._open_quotation(target) if target else False

    # --- The parts consumed under the contract, sent out --------------------
    delivery_picking_ids = fields.One2many(
        'stock.picking', 'infinity_technical_report_id',
        string='Material Deliveries', readonly=True)

    def _consumed_lines(self, lines=None):
        """The requested parts that are consumed and still to be sent.

        The unticked ones - of `lines`, or of the whole report - less any
        that are already on a transfer, gone out or waiting to. A move that
        was cancelled does not count, so those come back into the list; a
        part is matched by the line it came from rather than by its
        product, which is a guess the moment the same product is asked for
        twice.
        """
        self.ensure_one()
        if lines is None:
            lines = self.spare_requested_ids
        lines = lines.filtered(
            lambda line: line.product_id and not line.to_quotation)
        if not lines:
            return lines
        gone = self.env['stock.move'].search([
            ('infinity_spare_line_id', 'in', lines.ids),
            ('state', '!=', 'cancel'),
        ]).infinity_spare_line_id
        return lines - gone

    def _consumption_picking_type(self):
        """The operation type these transfers are raised under.

        The one chosen for the company in the Inventory settings. It used
        to be found by a name written here, so it could only ever be the
        one operation type, and renaming that broke the button.

        The company is the task's, not whoever is pressing: a user working
        across companies sends the stock out of the company the visit
        belongs to.
        """
        self.ensure_one()
        company = self.task_id.company_id or self.env.company
        picking_type = company.infinity_consumption_picking_type_id
        if not picking_type:
            raise UserError(_(
                'No operation type has been chosen for contract materials '
                'in %(company)s. Choose one in Inventory > Configuration > '
                'Settings, under Operations: "Contract Materials Operation '
                'Type".',
                company=company.display_name))
        return picking_type

    def _picking_project_field(self):
        """The field on a transfer that names a project, where there is one.

        Odoo's own stock.picking has none - this is a field somebody added,
        in Studio or in a module of their own - so it is looked for by what
        it points at rather than by a name guessed here. project_id is
        preferred where it exists, since that is what such a field is
        almost always called.
        """
        fields_of = self.env['stock.picking']._fields

        def names_a_project(name):
            field = fields_of.get(name)
            return bool(field and field.type == 'many2one'
                        and field.comodel_name == 'project.project')

        if names_a_project('project_id'):
            return 'project_id'
        for name in fields_of:
            if names_a_project(name):
                return name
        return None

    def action_deliver_consumed_materials(self):
        """Send out the parts that are consumed under the contract.

        The ones left unticked on Spare Parts Requested: nobody is billed
        for them, so they never reach a quotation and leave on a transfer
        instead.

        A transfer already raised and not yet gone out is opened rather
        than a second one made - somebody pressing twice is asking "did
        that work?", not asking for the parts again. It is kept in step
        with the lines in the meantime, see _infinity_redeliver_lines.
        Once it has been validated the parts have gone, and anything asked
        for since goes out on a transfer of its own.
        """
        self._infinity_refuse_locked_button()
        self.ensure_one()
        waiting = self._open_deliveries()[-1:]
        if waiting:
            # Brought up to date before it is shown. The lines keep it in
            # step as they are saved, but a transfer raised before they
            # learnt to - or a line that slipped past - is put right here
            # rather than opened looking like something else was asked for.
            self._infinity_undeliver_lines(
                self.spare_requested_ids.filtered('to_quotation'))
            self._infinity_redeliver_lines(self.spare_requested_ids)
            self._infinity_log_action(_(
                'Issue Contract Materials: transfer %s brought up to date.', waiting.name))
            return self._open_picking(waiting)

        lines = self._consumed_lines()
        if not lines:
            # nothing new to send: show the last one rather than nothing
            latest = self.delivery_picking_ids.sorted('id')[-1:]
            self._infinity_log_action(_(
                'Issue Contract Materials pressed: nothing new to send.'))
            return self._open_picking(latest) if latest else False
        picking = self._infinity_new_delivery(lines)
        if picking:
            self._infinity_log_action(_(
                'Issue Contract Materials: %(count)s part(s) sent on transfer %(picking)s.',
                count=len(lines), picking=picking.name))
        return self._open_picking(picking) if picking else False

    def _infinity_new_delivery(self, lines):
        """Raise a transfer of its own for these consumed parts.

        The first one, from the button, and each one after a transfer has
        been validated: that one is stock that has left and takes nothing
        more, so what is asked for since goes out by itself.
        """
        self.ensure_one()
        partner = self.task_partner_id or self.agreement_partner_id
        if not (lines and partner):
            return self.env['stock.picking']

        picking_type = self._consumption_picking_type()
        # Where the stock leaves from is the operation type's to say. A
        # source written here would be right for one operation type and
        # wrong for every other that could now be chosen - another
        # warehouse's, sending out of this one's shelves.
        source = picking_type.default_location_src_id
        destination = (picking_type.default_location_dest_id
                       or partner.property_stock_customer)
        if not (source and destination):
            raise UserError(_(
                'The operation type "%(kind)s" has no default source or '
                'destination location. Set them on the operation type: '
                'stock cannot be moved without both.',
                kind=picking_type.display_name))

        values = {
            'partner_id': partner.id,
            'picking_type_id': picking_type.id,
            'location_id': source.id,
            'location_dest_id': destination.id,
            'origin': self.serial_number or self.task_name or '',
            'infinity_technical_report_id': self.id,
            'move_ids': [
                (0, 0, {
                    'product_id': line.product_id.id,
                    'product_uom_qty': line.qty,
                    'product_uom': line.product_id.uom_id.id,
                    'location_id': source.id,
                    'location_dest_id': destination.id,
                    'infinity_spare_line_id': line.id,
                    'description_picking': self._infinity_from_report(
                        line.product_id._get_picking_description(picking_type)
                        or line.product_id.display_name),
                })
                for line in lines
            ],
        }
        project_field = self._picking_project_field()
        if project_field and self.task_project_id:
            values[project_field] = self.task_project_id.id

        return self._infinity_env('stock.picking').create(values)

    # --- Keeping the transfer in step with the lines -----------------------
    # The transfer is meant to be what this report is sending out, so it
    # keeps up the way the quotation does: a consumed part added goes onto
    # it, one edited is edited on it, one withdrawn - or ticked Quote -
    # comes off it. All of it stops at the same line the quotation's does.
    # A transfer that has been validated is stock that has left, and a
    # report does not reach into that; what went out went out.

    def _open_deliveries(self):
        """This report's transfers that have not gone out yet."""
        self.ensure_one()
        return self.delivery_picking_ids.filtered(
            lambda picking: picking.state not in ('done', 'cancel')
        ).sorted('id')

    def _infinity_delivery_moves(self, lines):
        """The moves, on transfers still open, that send these parts out."""
        self.ensure_one()
        if not lines:
            return self.env['stock.move']
        return self._open_deliveries().move_ids.filtered(
            lambda move: move.infinity_spare_line_id in lines
            and move.state not in ('done', 'cancel'))

    def _infinity_add_moves(self, picking, lines, confirm):
        """Put a move for each of these parts on this transfer.

        `confirm` says whether the transfer had already been marked to do,
        and it is asked for rather than read here: taking the old move off
        first can leave the transfer with nothing on it, which reads as a
        draft again by the time this runs.
        """
        self.ensure_one()
        self._infinity_env('stock.move').create([{
            'product_id': line.product_id.id,
            'product_uom_qty': line.qty,
            'product_uom': line.product_id.uom_id.id,
            'location_id': picking.location_id.id,
            'location_dest_id': picking.location_dest_id.id,
            'picking_id': picking.id,
            'infinity_spare_line_id': line.id,
            'description_picking': self._infinity_from_report(
                line.product_id._get_picking_description(picking.picking_type_id)
                or line.product_id.display_name),
        } for line in lines])
        if confirm:
            # Somebody has already marked the transfer to do. A move added
            # after that arrives as a draft inside it and would sit there
            # unreserved; confirming picks up exactly the draft ones.
            picking.action_confirm()

    def _infinity_drop_moves(self, moves):
        """Take these moves off a transfer that has not gone out.

        Cancelled first where the transfer was already under way, which
        lets go of whatever stock had been reserved for them.
        """
        under_way = moves.filtered(lambda move: move.state != 'draft')
        if under_way:
            under_way._action_cancel()
        moves.unlink()

    def _infinity_deliver_lines(self, lines):
        """Put these consumed parts on the transfer waiting to go out.

        Where every transfer so far has been validated, or cancelled, a
        new one is raised for them: a transfer that has gone out takes
        nothing more. Where none has ever been raised nothing happens - the
        first is the button's, the way the first quotation is.
        """
        self.ensure_one()
        if not self.delivery_picking_ids:
            # nothing issued yet: the first transfer is the button's
            return
        # less the ones already on a transfer - one that went out on an
        # earlier transfer is not sent a second time on this one
        lines = self._consumed_lines(lines)
        if not lines:
            return
        picking = self._open_deliveries()[-1:]
        if picking:
            self._infinity_add_moves(
                picking, lines, confirm=picking.state != 'draft')
        elif self.delivery_picking_ids:
            self._infinity_new_delivery(lines)

    def _infinity_redeliver_lines(self, lines):
        """Carry a change to these consumed parts onto the open transfer.

        A new quantity is written onto the move. A new product replaces
        it: a move that has been marked to do holds a reservation of the
        old product, and rewriting the product underneath that leaves the
        reservation describing stock nobody is sending.
        """
        self.ensure_one()
        for line in lines.filtered(
                lambda line: line.product_id and not line.to_quotation):
            moves = self._infinity_delivery_moves(line)
            if not moves:
                # asked for after the transfer was raised, or unticked
                # after being quoted
                self._infinity_deliver_lines(line)
                continue
            if len(moves) == 1 and moves.product_id == line.product_id:
                moves.product_uom_qty = line.qty
                continue
            picking = moves[:1].picking_id
            under_way = picking.state != 'draft'
            self._infinity_drop_moves(moves)
            self._infinity_add_moves(picking, line, confirm=under_way)

    def _infinity_undeliver_lines(self, lines):
        """Take these parts off the open transfer.

        For a part withdrawn, and for one ticked Quote after all: it is
        being charged for now and belongs on the quotation instead.
        """
        self.ensure_one()
        moves = self._infinity_delivery_moves(lines)
        if moves:
            self._infinity_drop_moves(moves)

    def _open_picking(self, picking):
        """Show a transfer, the way the quotation is shown."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': picking.display_name,
            'res_model': 'stock.picking',
            'res_id': picking.id,
            'view_mode': 'form',
        }

    def _infinity_env(self, model):
        """`model`, free of the default_ values this screen was opened with.

        The actions that open an Agreement and a Technical Report carry a
        default_name - 'Agreement' and 'Technical Report' - and a button on
        those forms is called with the same context, which then reaches
        every create inside it.

        Odoo takes a transfer's reference from the operation type's
        sequence only when no default_name is in sight:

            if vals.get('name', '/') == '/' and defaults.get('name', '/') == '/'

        so the sequence was never asked, every transfer raised from here
        was named 'Technical Report', and the second one broke the unique
        constraint on a reference. The same default named the quotations
        this screen raised, and the description of every line on them.

        One cause, three symptoms. Cleared here rather than by dropping
        default_name from the actions, where it is deliberate: a record
        made from those screens is meant to be named for what it is.
        """
        self.ensure_one()
        return self.env[model].with_context(clean_context(self.env.context))


    def _quotable_lines(self, lines=None):
        """The requested parts that are charged for and still to be quoted.

        The ticked ones - of `lines`, or of the whole report - less any
        already on an order that still stands, quotation or confirmed.
        Matched by the line a quotation line came from, not by product. A
        cancelled order does not count, so its parts come back into the
        list.
        """
        self.ensure_one()
        if lines is None:
            lines = self.spare_requested_ids
        lines = lines.filtered(
            lambda line: line.product_id and line.to_quotation)
        if not lines:
            return lines
        taken = self.env['sale.order.line'].search([
            ('infinity_spare_line_id', 'in', lines.ids),
            ('order_id.state', '!=', 'cancel'),
        ]).infinity_spare_line_id
        return lines - taken

    def _infinity_open_quotation(self):
        """The quotation this report's parts go on, while there is one.

        Shared by every visit to the same project for the same customer:
        the newest quotation this module has raised for them that is still
        a quotation. The customer is compared as a company, so two visits
        booked under different contacts of one customer share it too.

        A quotation somebody made by hand in Sales for the same customer
        is not one of them - parts from a visit are not dropped into an
        offer somebody else is writing. And without a project there is
        nothing to share across, so the report keeps to its own.
        """
        self.ensure_one()
        domain = [('state', 'in', ('draft', 'sent')),
                  ('infinity_technical_report_id', '!=', False)]
        partner = self.task_partner_id or self.agreement_partner_id
        customer = partner.commercial_partner_id
        if self.task_project_id and customer:
            domain += [
                ('project_id', '=', self.task_project_id.id),
                ('partner_id.commercial_partner_id', '=', customer.id),
            ]
        else:
            domain += [('infinity_technical_report_id', '=', self.id)]
        return self.env['sale.order'].search(domain, order='id desc', limit=1)

    def _quotation_is_open(self):
        """Whether there is a quotation open for this report's parts."""
        self.ensure_one()
        return bool(self._infinity_open_quotation())

    def _infinity_quote_pending(self, lines):
        """Quote whichever of these parts no order carries yet.

        Onto the open quotation where there is one. Where there is none -
        the last one has been confirmed, or cancelled - on a new one: an
        order somebody agreed to takes nothing more. Where this report's
        button has never been pressed nothing happens, and it makes the
        first.
        """
        self.ensure_one()
        # Answered without searching the order lines: this runs on every
        # part added, by people who may not read sales.
        if not self.sale_quotation_id:
            return
        lines = self._quotable_lines(lines)
        if not lines:
            return
        if self._infinity_open_quotation():
            self._infinity_quote_lines(lines)
        else:
            self._infinity_quote_new(lines)

    def _infinity_from_report(self, description):
        """`description`, with the report it came from written under it -
        so a quotation line or a transfer line says where it was asked
        for, wherever it is read: on the order, the transfer, the slip."""
        self.ensure_one()
        note = _('From Technical Report %s',
                 self.serial_number or self.task_name or self.name or '').strip()
        return '%s\n%s' % (description, note) if description else note

    def _infinity_quote_values(self, line):
        """A quotation line for this requested part."""
        return {
            'product_id': line.product_id.id,
            # The description written out rather than left to be
            # computed. It was added in 0.94 against the words 'Technical
            # Report' appearing in it, which was in fact the default_name
            # leaking in - see _infinity_env, where that is now cleared at
            # the source. It is kept because it is still the right value.
            'name': self._infinity_from_report(
                line.product_id.get_product_multiline_description_sale()),
            # The quantity as the engineer wrote it, including a zero. A
            # quantity nobody asked for is not a detail to invent on their
            # behalf.
            'product_uom_qty': line.qty,
            # The line this came from: the only thing joining a quotation
            # line back to the part that asked for it. Matching by product
            # instead would be a guess the moment the same product is
            # asked for twice - and on a shared quotation, by two visits.
            'infinity_spare_line_id': line.id,
        }

    def _infinity_quote_new(self, lines):
        """Quote these parts on a quotation of their own.

        The first, from the button, and each one after the last was
        confirmed: that one is an order somebody agreed to and cannot take
        a new line. The visits to this project for this customer share it
        from then on.
        """
        self.ensure_one()
        lines = lines.filtered(
            lambda line: line.product_id and line.to_quotation)
        partner = self.task_partner_id or self.agreement_partner_id
        if not (lines and partner):
            return self.env['sale.order']
        order = self._infinity_env('sale.order').create({
            'partner_id': partner.id,
            # sale_project's own field, and what the quotation is shared
            # by. Its view limits the choice to billable projects, but
            # that is a domain on a dropdown, not a constraint - and since
            # 0.60 every project is billable anyway.
            'project_id': self.task_project_id.id or False,
            'origin': self.serial_number or self.task_name or '',
            'infinity_technical_report_id': self.id,
            'order_line': [(0, 0, self._infinity_quote_values(line))
                           for line in lines],
        })
        self.sale_quotation_id = order
        return order

    def _infinity_origin_with_me(self, order):
        """The order's Source Document, with this visit added to it.

        A shared quotation is fed by several visits, and the source
        document is where Sales looks to see what an order came from.
        """
        mine = self.serial_number or self.task_name or ''
        parts = [part.strip() for part in (order.origin or '').split(',')
                 if part.strip()]
        if mine and mine not in parts:
            parts.append(mine)
        return ', '.join(parts)

    def _infinity_quote_lines(self, lines):
        """Put these requested parts on the open quotation.

        Whichever visit raised it: see _infinity_open_quotation. Nothing
        happens where there is none open.
        """
        self.ensure_one()
        order = self._infinity_open_quotation()
        if not order:
            return
        lines = lines.filtered(
            lambda line: line.product_id and line.to_quotation)
        if not lines:
            return
        order.with_context(clean_context(self.env.context)).write({
            'origin': self._infinity_origin_with_me(order),
            'order_line': [(0, 0, self._infinity_quote_values(line))
                           for line in lines],
        })
        self.sale_quotation_id = order

    def _infinity_quoted_lines(self, lines):
        """The lines, on quotations still open, these parts were quoted as.

        Found through the parts themselves rather than through one
        quotation: on a shared quotation the report is not the only one
        with lines on it, and a part may still sit on an older open
        quotation from before they were shared.
        """
        self.ensure_one()
        if not lines:
            return self.env['sale.order.line']
        return self.env['sale.order.line'].search([
            ('infinity_spare_line_id', 'in', lines.ids),
            ('order_id.state', 'in', ('draft', 'sent')),
        ])

    def _infinity_requote_lines(self, lines):
        """Carry a change to these parts onto the quotation.

        A part on an open quotation is edited there. A part on an order
        that has been confirmed never gets here: its line is closed on the
        report and refuses the edit - see SpareRequested.infinity_locked.
        And a part on no order at all, ticked Quote after the last
        quotation was confirmed, say, is quoted the way a newly added one
        is.
        """
        self.ensure_one()
        pending = lines.browse()
        for line in lines.filtered(
                lambda line: line.product_id and line.to_quotation):
            quoted = self._infinity_quoted_lines(line)
            if not quoted:
                pending |= line
                continue
            quoted.write({
                'product_id': line.product_id.id,
                'name': self._infinity_from_report(
                    line.product_id.get_product_multiline_description_sale()),
                'product_uom_qty': line.qty,
            })
        self._infinity_quote_pending(pending)

    def _infinity_unquote_lines(self, lines):
        """Take these parts off whatever open quotation carries them.

        A quotation that has been confirmed is left alone: the customer
        agreed to what was on it, and a report cannot take a line out of
        something somebody has already said yes to.
        """
        self.ensure_one()
        quoted = self._infinity_quoted_lines(lines)
        orders = quoted.order_id
        quoted.unlink()
        # A visit whose last part has left a shared quotation is no longer
        # one of its sources. The visit that raised it stays named on it
        # whatever is left, the way it always was.
        mine = self.serial_number or self.task_name or ''
        ours = self.spare_requested_ids
        for order in orders:
            if order.infinity_technical_report_id.id == self.id or not mine:
                continue
            if order.order_line.filtered(
                    lambda order_line: order_line.infinity_spare_line_id in ours):
                continue
            parts = [part.strip() for part in (order.origin or '').split(',')
                     if part.strip() and part.strip() != mine]
            order.origin = ', '.join(parts)

    def _open_quotation(self, order=None):
        """A quotation on its own form - this report's last, by default."""
        self.ensure_one()
        order = order or self.sale_quotation_id
        return {
            'type': 'ir.actions.act_window',
            'name': order.display_name,
            'res_model': 'sale.order',
            'res_id': order.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def _machine_serial(self):
        """The serial of the machine this report is about.

        One Sales Order carries one contract and one machine, so the machine
        under a task is the machine on the order behind it - the order the
        Agreement is built from where there is one, otherwise the first of
        the orders this report is allowed to read.

        The order's own number is asked before the contract's. It is the
        order that says which machine this customer was actually sent: it
        is filled in from the serial chosen on the line and corrected again
        when the goods go out. The contract's number is typed by hand, and
        where the two disagree it is the one that has gone stale - so it
        only stands in when the order has nothing to say.
        """
        self.ensure_one()
        orders = (
            self.agreement_sale_order_id
            or self._allowed_sale_orders()
            # the strict rule above wants task, project and order to name one
            # customer; where they do not, the task's own lookup still finds
            # the order its project was sold under
            or self.task_id._infinity_sale_order()
        )
        for order in orders:
            serial = (
                order.service_contract_machine_serial_number
                or order.service_contract_id.machine_serial_number
                or ''
            ).strip()
            if serial:
                return serial
        return ''

    def _it_serial(self):
        """The IT serial of the same machine, found the same way.

        Asked in the same order as the printing serial and over the same
        orders, so a report cannot end up carrying two numbers that belong
        to two different machines.
        """
        self.ensure_one()
        orders = (
            self.agreement_sale_order_id
            or self._allowed_sale_orders()
            or self.task_id._infinity_sale_order()
        )
        for order in orders:
            serial = (
                order.service_contract_it_serial_number
                or order.service_contract_id.it_serial_number
                or ''
            ).strip()
            if serial:
                return serial
        return ''

    # --- Spare parts ------------------------------------------------------
    # What was asked for, and what actually went in - two separate lists,
    # because a part requested is not a part fitted.
    spare_requested_ids = fields.One2many(
        'infinity.technical.report.spare.requested', 'report_id',
        string='Spare Parts Requested')
    spare_installed_ids = fields.One2many(
        'infinity.technical.report.spare.installed', 'report_id',
        string='Spare Parts Installed')

    # --- What was found, and what it took ---------------------------------
    # Html, so a diagnosis can be laid out - a list of what was checked, a
    # line in bold, a table of readings. Odoo's editor grows with what is
    # written into it just as the plain text box did.
    technical_diagnosis = fields.Html(string='Technical Diagnosis')
    work_time_hours = fields.Float(string='Work Time (Hours)', tracking=50)
    travel_time_hours = fields.Float(string='Travel Time (Hours)', tracking=60)

    # --- Signed off -------------------------------------------------------
    fse_signature = fields.Binary(string='FSE Signature', attachment=True)
    customer_signature = fields.Binary(string='Customer Signature', attachment=True)
    customer_comments = fields.Text(string='Customer Comments', tracking=150)

    def _infinity_print_text(self, field_name):
        """A plain-text field ready for the PDF, a paragraph per line, each
        running in the direction of its own first letter."""
        self.ensure_one()
        lines = []
        for line in (self[field_name] or '').splitlines():
            direction = _text_direction(line) or 'ltr'
            lines.append(Markup('<div dir="%s" style="text-align:%s;">%s</div>') % (
                direction, 'right' if direction == 'rtl' else 'left',
                line if line.strip() else Markup('&#160;')))
        return Markup('').join(lines)

    def _infinity_print_html(self, field_name):
        """A rich-text field ready for the PDF: every paragraph, list item
        and cell set to run in the direction of its own first letter.
        Left alone wherever somebody already chose a direction in the
        editor."""
        self.ensure_one()
        content = self[field_name]
        if not content:
            return Markup('')
        root = lxml_html.fragment_fromstring(str(content), create_parent='div')
        direction = _text_direction(root.text_content())
        if not direction:
            return Markup('')
        _set_direction(root, direction)
        for element in root.iter():
            if element is root or element.tag not in _BLOCK_TAGS or element.get('dir'):
                continue
            own = _text_direction(element.text_content())
            if own:
                _set_direction(element, own)
        return Markup(lxml_html.tostring(root, encoding='unicode'))

    def _last_serial_counter(self, engineer, year):
        """The highest number this engineer has been given this year.

        Read straight from the table rather than through search(): searching
        from inside a compute makes Odoo flush the very fields being computed,
        and that is a loop back into here.
        """
        self.env.cr.execute(
            """
            SELECT COALESCE(MAX(serial_counter), 0)
            FROM infinity_technical_report
            WHERE serial_engineer_id = %s AND serial_year = %s
            """,
            (engineer.id, year),
        )
        return self.env.cr.fetchone()[0]

    @api.depends('name', 'task_id.name')
    def _compute_display_name(self):
        """Name reports after their task so the picker lists task names."""
        for record in self:
            if record.task_id:
                record.display_name = '%s / %s' % (record.task_id.name, record.name)
            else:
                record.display_name = record.name

    # --- Agreement: the contract terms of the Sales Order that this task's
    # --- project belongs to. Read live (not stored) so the Agreement always
    # --- reflects the order as it stands.

    # --- One customer, or no Agreement ------------------------------------
    # The contract only covers the customer it was signed with, so the task,
    # its project and the Sales Order all have to name the same one. Where
    # they do not, no order is offered and no contract is shown - the
    # customer is the user's to choose, and choosing somebody else's simply
    # means this project's contract does not apply.

    agreement_block_reason = fields.Char(
        string='No Agreement Because', compute='_compute_agreement_block_reason')

    @api.depends('task_id.partner_id', 'task_id.project_id',
                 'task_id.project_id.partner_id')
    def _compute_agreement_block_reason(self):
        for record in self:
            record.agreement_block_reason = record._agreement_block_reason()

    def _agreement_block_reason(self):
        """Why this task's contract cannot be shown, in the user's words -
        or False when nothing stands in the way."""
        self.ensure_one()
        task = self.task_id
        if not task:
            return False
        project = task.project_id
        if not project:
            return _('This task is not on a project, so there is no contract to show.')
        if not task.partner_id:
            return _('This task has no customer, so there is no contract to show.')
        if not project.partner_id:
            return _(
                'The project %(project)s has no customer, so there is nothing '
                'to check this task\'s customer against.',
                project=project.display_name)
        # compared by company: a task for a contact and a project for the
        # company that contact belongs to are the same customer
        if task.partner_id.commercial_partner_id != project.partner_id.commercial_partner_id:
            return _(
                'This task is for %(task_partner)s, but the project %(project)s '
                'is for %(project_partner)s - a contract is only shown when the '
                'task, the project and the Sales Order are all for the same '
                'customer.',
                task_partner=task.partner_id.display_name,
                project=project.display_name,
                project_partner=project.partner_id.display_name)
        return False

    # Found from the task's project to begin with, but left editable so a
    # different order can be picked - everything below follows whichever one
    # is selected.
    agreement_sale_order_id = fields.Many2one(
        'sale.order', string='Sales Order',
        compute='_compute_agreement_sale_order', store=True, readonly=False, tracking=160)

    @api.depends('task_id.project_id', 'task_id.partner_id',
                 'task_id.project_id.partner_id')
    def _compute_agreement_sale_order(self):
        """Fill the order in from the task's project, and keep a hand-picked
        one only while it still belongs to this task.

        The field is computed and editable at once, so every recompute is a
        chance to wipe a deliberate choice - but holding on to one regardless
        is just as wrong: change the task's customer and the Agreement would
        go on showing the previous customer's order.
        """
        for record in self:
            chosen = record.agreement_sale_order_id
            partner = record.task_id.partner_id
            if record._agreement_block_reason():
                record.agreement_sale_order_id = False
                continue

            # A Technical Report follows its task's Agreement, because the
            # Agreement is the only screen where the order is picked. Its
            # own value is a guess and is not allowed to win. Not added to
            # this compute's depends: the field it would watch is the field
            # this compute writes, which is a cycle.
            if record.report_type == 'technical_report':
                sibling = record._agreement_sibling_order()
                if sibling:
                    record.agreement_sale_order_id = sibling
                    continue

            if chosen and chosen.partner_id.commercial_partner_id == partner.commercial_partner_id:
                record.agreement_sale_order_id = chosen
            else:
                record.agreement_sale_order_id = record._agreement_default_order()

    # The orders that may be picked above: the quotations and the confirmed
    # orders for this task's project and customer. Quotations too, because
    # the project and its site survey come before the sale - the machine is
    # being quoted for while its Agreement is already being looked at. Worked out here rather than as a domain on the field,
    # because the field linking an order to a project is not always stored
    # and a domain cannot search one that isn't.
    agreement_allowed_order_ids = fields.Many2many(
        'sale.order', string='Selectable Sales Orders',
        compute='_compute_agreement_allowed_orders')

    @api.depends('task_id.project_id', 'task_id.partner_id',
                 'task_id.project_id.partner_id')
    def _compute_agreement_allowed_orders(self):
        for record in self:
            record.agreement_allowed_order_ids = record._allowed_sale_orders()

    def _agreement_default_order(self):
        """The order an Agreement starts on, before anybody picks one.

        The task's project's order where that is one the Agreement may
        show. Otherwise the best of those it may: a confirmed order before
        a quotation, the newest first.
        """
        self.ensure_one()
        found = self._find_sale_order()
        allowed = self._allowed_sale_orders()
        if not allowed or found in allowed:
            return found
        return allowed[:1]

    def _allowed_sale_orders(self):
        """Quotations and confirmed orders for this task's project and
        customer.

        Not the quotations a visit raised for its spare parts: those are
        orders for parts, not for the machine, and carry no contract.
        Cancelled ones neither - nobody is buying anything there.
        """
        self.ensure_one()
        SaleOrder = self.env['sale.order']
        project = self.task_id.project_id
        partner = self.task_id.partner_id
        if self._agreement_block_reason():
            return SaleOrder

        domain = [
            ('state', 'in', ('draft', 'sent', 'sale', 'done')),
            ('infinity_technical_report_id', '=', False),
            # the company and everyone under it - an order raised for a
            # contact belongs to the same customer as one raised for the firm
            ('partner_id', 'child_of', partner.commercial_partner_id.id),
        ]

        # a) search on the link when it is stored
        for field_name in ('project_id', 'project_ids'):
            field = SaleOrder._fields.get(field_name)
            if field is not None and field.store:
                orders = SaleOrder.search(domain + [(field_name, '=', project.id)])
                if orders:
                    return self._confirmed_first(orders)

        # b) otherwise read it per order, over the allowed ones only
        matching = SaleOrder
        for order in SaleOrder.search(domain):
            for field_name in ('project_id', 'project_ids'):
                if field_name in order._fields and project in order[field_name]:
                    matching |= order
                    break
        return self._confirmed_first(matching)

    @staticmethod
    def _confirmed_first(orders):
        """Confirmed orders before quotations, the newest first in each.

        Whatever reads these orders one after another for an answer - the
        machine's serial, say - asks the sold machine before the one only
        being quoted for."""
        return orders.sorted(
            lambda order: (order.state in ('sale', 'done'), order.id),
            reverse=True)
    # --- The Sales Kit on the Agreement --------------------------------------
    # What the machine was sold as: every kit on the chosen order, with the
    # components its Bill of Materials builds it from and how many of each
    # this order takes. The Engine is marked and carries the serial the
    # order chose for it. Nothing at all where the order holds no kit.
    #
    # Written out as a table rather than linked as records: the people
    # reading an Agreement are not all allowed into Manufacturing, and a
    # list of Bill of Materials lines would refuse to open for them.
    agreement_kit_details = fields.Html(
        string='Sales Kit', compute='_compute_agreement_kit_details',
        sanitize=False)

    @api.depends('agreement_sale_order_id',
                 'agreement_sale_order_id.order_line.product_id',
                 'agreement_sale_order_id.order_line.product_uom_qty',
                 'agreement_sale_order_id.order_line.machine_lot_id')
    def _compute_agreement_kit_details(self):
        Bom = self.env['mrp.bom'].sudo()
        for record in self:
            order = record._agreement_order().sudo()
            rows = []
            for line in order.order_line:
                product = line.product_id
                if not product:
                    continue
                bom = Bom._bom_find(product, company_id=order.company_id.id,
                                    bom_type='phantom').get(product)
                if not bom or not bom.bom_line_ids:
                    continue
                rows.append(Markup(
                    '<tr class="table-active"><td colspan="3"><strong>%s</strong></td>'
                    '<td class="text-end"><strong>%s</strong></td></tr>'
                ) % (product.display_name, record._infinity_qty(line.product_uom_qty)))
                per_kit = (line.product_uom_qty / bom.product_qty) if bom.product_qty else 0
                for component in bom.bom_line_ids:
                    engine = ''
                    if component.engine:
                        engine = Markup('<span class="badge text-bg-success">%s</span>') % _('Engine')
                        if line.machine_lot_id:
                            engine += Markup(' %s') % line.machine_lot_id.name
                    rows.append(Markup(
                        '<tr><td>%s</td><td>%s</td><td>%s</td>'
                        '<td class="text-end">%s</td></tr>'
                    ) % (component.product_id.default_code or '',
                         component.product_id.name or '', engine,
                         record._infinity_qty(component.product_qty * per_kit)))
            if not rows:
                record.agreement_kit_details = False
                continue
            head = Markup(
                '<table class="table table-sm table-bordered mb-0"><thead><tr>'
                '<th style="width:20%%">%s</th><th>%s</th><th style="width:22%%"></th>'
                '<th class="text-end" style="width:12%%">%s</th></tr></thead><tbody>'
            ) % (_('P/N'), _('Component'), _('Qty'))
            record.agreement_kit_details = head + Markup('').join(rows) + Markup('</tbody></table>')

    @staticmethod
    def _infinity_qty(quantity):
        """A quantity as it is read: 2, not 2.0; 1.5 stays 1.5."""
        return ('%.3f' % quantity).rstrip('0').rstrip('.') or '0'

    agreement_service_contract_id = fields.Many2one(
        'infinity.service.contract', string='SLA Sub Type', compute='_compute_agreement', readonly=True)
    agreement_full_name = fields.Selection([
        ('warranty', 'Warranty'),
        ('labor_annual_contract', 'Labor Annual Contract'),
        ('service_maintenance_annual_contract', 'Service Maintenance Annual Contract'),
        ('full_service_maintenance_annual_contract', 'Full Service Maintenance Annual Contract'),
        ('cost_per_click', 'Cost Per Click'),
        ('time_material', 'Time & Material'),
    ], string='Full Name', compute='_compute_agreement', readonly=True)
    agreement_abbreviation = fields.Selection([
        ('w', 'W'), ('labor', 'Labor'), ('sma', 'S.M.A'),
        ('fsma', 'F.S.M.A'), ('cpp', 'CPP'), ('tm', 'T&M'),
    ], string='Abbreviation', compute='_compute_agreement', readonly=True)
    agreement_sub_type_value = fields.Char(
        string='SLA Sub Type Value', compute='_compute_agreement', readonly=True)
    agreement_from_date = fields.Date(
        string='From Date', compute='_compute_agreement', readonly=True)
    agreement_to_date = fields.Date(
        string='To Date', compute='_compute_agreement', readonly=True)
    agreement_sla = fields.Float(
        string='SLA', compute='_compute_agreement', readonly=True)
    agreement_sla_unit = fields.Selection([
        ('hours', 'Hours'), ('days', 'Days'),
    ], string='SLA Unit', compute='_compute_agreement', readonly=True)
    agreement_hours = fields.Float(
        string='Hours', compute='_compute_agreement', readonly=True)
    # The contract's own copy, which since 0.59 is no longer the one that
    # decides: machine_serial_number asks the order first. Named apart from
    # it so a search list does not offer 'Machine Serial Number' twice; the
    # Agreement form still shows it under the short name, where it is the
    # only serial on screen.
    agreement_machine_serial_number = fields.Char(
        string='Contract Printing Serial Number',
        compute='_compute_agreement', readonly=True)
    # Named apart from it_serial_number for the same reason
    # agreement_machine_serial_number is: two fields of one model sharing a
    # label is what Odoo warns about, and a search list offering 'IT Serial
    # Number' twice tells nobody which is which. The Agreement form shows it
    # under the short name, where it is the only one on screen.
    agreement_it_serial_number = fields.Text(
        string='Contract IT Serial Number',
        compute='_compute_agreement', readonly=True)
    # What the contract says the machine is. Named apart from the report's
    # own machine_model and manufacturer for the reason the serials above
    # are: two fields of one model sharing a label is what Odoo warns about,
    # and a search list offering 'Machine Model' twice tells nobody which is
    # which. The Agreement group shows them under the short names, where
    # they are the only pair on screen.
    agreement_machine_model = fields.Text(
        string='Contract Machine Model',
        compute='_compute_agreement', readonly=True)
    agreement_manufacturer = fields.Text(
        string='Contract Manufacturer',
        compute='_compute_agreement', readonly=True)
    agreement_included_copies = fields.Integer(
        string='Included Copies', compute='_compute_agreement', readonly=True)
    agreement_paper_size = fields.Selection([
        ('a3', 'A3'), ('a4', 'A4'),
    ], string='Paper Size', compute='_compute_agreement', readonly=True)
    agreement_min_number_of_copies = fields.Integer(
        string='Min Number of Copies', compute='_compute_agreement', readonly=True)
    agreement_max_number_of_copies = fields.Integer(
        string='Max Number of Copies', compute='_compute_agreement', readonly=True)
    agreement_volume = fields.Integer(
        string='Volume', compute='_compute_agreement', readonly=True)
    agreement_limited_rv_visits = fields.Integer(
        string='Limited RV Visits', compute='_compute_agreement', readonly=True)
    agreement_limited_pm_visits = fields.Integer(
        string='Limited PM Visits', compute='_compute_agreement', readonly=True)
    agreement_limited_em_visits = fields.Integer(
        string='Limited EM Visits', compute='_compute_agreement', readonly=True)
    agreement_unlimited_em_visits = fields.Boolean(
        string='Unlimited EM Visits', compute='_compute_agreement', readonly=True)
    agreement_spare_parts = fields.Boolean(
        string='Spare Parts', compute='_compute_agreement', readonly=True)
    agreement_pm_parts = fields.Boolean(
        string='PM Parts', compute='_compute_agreement', readonly=True)
    agreement_consumables_including_image_unit = fields.Boolean(
        string='Consumables Including Image Unit', compute='_compute_agreement', readonly=True)
    agreement_consumables_excluding_image_unit = fields.Boolean(
        string='Consumables Excluding Image Unit', compute='_compute_agreement', readonly=True)
    agreement_plain_media = fields.Boolean(
        string='Plain Media', compute='_compute_agreement', readonly=True)
    agreement_pre_printed_media = fields.Boolean(
        string='Pre-Printed Media', compute='_compute_agreement', readonly=True)
    agreement_operators = fields.Boolean(
        string='Operators', compute='_compute_agreement', readonly=True)
    agreement_owned_machines = fields.Boolean(
        string='Owned Machines', compute='_compute_agreement', readonly=True)
    agreement_site = fields.Boolean(
        string='Site', compute='_compute_agreement', readonly=True)
    agreement_machines_rent = fields.Boolean(
        string='Machines Rent', compute='_compute_agreement', readonly=True)

    def _find_sale_order(self):
        """The Sales Order behind this report's task - see
        project.task._infinity_sale_order()."""
        self.ensure_one()
        if not self.task_id:
            return self.env['sale.order']
        return self.task_id._infinity_sale_order()

    def _agreement_order(self):
        """The Sales Order every agreement_ field on this record reads.

        This record's own, and failing that the one picked on its task's
        Agreement.

        A task carries two records of this model, an Agreement and a
        Technical Report, and the order is chosen by hand on the Agreement
        - that is the screen with the list of orders this task is allowed.
        The Technical Report worked its own out from the task's project
        instead, which finds nothing wherever the project and the order
        are not joined by a stored field. So every contract term on the
        report read as empty while the Agreement beside it showed them
        all: the Max Copies was not failing to travel, it had no order to
        travel from.

        Read-only on purpose. task._get_technical_report() would do this
        lookup too, but it creates the record when there is none, and a
        compute is no place to write.
        """
        self.ensure_one()
        # The sibling first, and that order matters. A Technical Report's
        # form has no order field on it at all - look for
        # agreement_sale_order_id in the views and it appears once, on the
        # Agreement - so the value sitting on a report is never somebody's
        # choice, it is _find_sale_order's guess from the task's project.
        # A guess must not outrank the one order a person actually picked,
        # and while it did, a report whose guess landed on another of that
        # customer's orders read every contract term as zero.
        return self._agreement_sibling_order() or self.agreement_sale_order_id

    def _agreement_sibling_order(self):
        """The order picked on this task's Agreement, read on its own.

        Separate from _agreement_order so that the compute of
        agreement_sale_order_id can use it: that method has already
        decided not to keep this record's own value, and anything reading
        the field again there would hand back the value just rejected.
        """
        self.ensure_one()
        if self.report_type != 'technical_report' or not self.task_id:
            return self.env['sale.order']
        agreement = self.task_id.with_context(
            active_test=False).technical_report_ids.filtered(
            lambda other: other.report_type == 'agreement')[:1]
        return agreement.agreement_sale_order_id

    # Every agreement_X on this model is the order's service_contract_X,
    # named once. It used to be named twice - a dict of values and a list of
    # field names to copy them into - and the two drifted the moment a field
    # was added to one of them: the compute then left agreement_X unassigned
    # and Odoo refused to read the record at all. Naming them once is what
    # stops that happening again.
    _AGREEMENT_SNAPSHOT = (
        'from_date',
        'to_date',
        'sla',
        'sla_unit',
        'hours',
        'machine_serial_number',
        'it_serial_number',
        'machine_model',
        'manufacturer',
        'paper_size',
        'min_number_of_copies',
        'max_number_of_copies',
        'volume',
        'limited_rv_visits',
        'limited_pm_visits',
        'limited_em_visits',
        'unlimited_em_visits',
        'spare_parts',
        'pm_parts',
        'consumables_including_image_unit',
        'included_copies',
        'consumables_excluding_image_unit',
        'plain_media',
        'pre_printed_media',
        'operators',
        'owned_machines',
        'site',
        'machines_rent',
    )

    # The sibling's choice is watched as well as this record's own. Safe to
    # depend on: this compute writes the agreement_ terms, never
    # agreement_sale_order_id itself, so there is no cycle to fall into.
    @api.depends('agreement_sale_order_id', 'task_id',
                 'task_id.technical_report_ids.agreement_sale_order_id')
    def _compute_agreement(self):
        for record in self:
            order = record._agreement_order()
            record.agreement_service_contract_id = order.service_contract_id if order else False
            record.agreement_full_name = order.service_contract_full_name if order else False
            record.agreement_abbreviation = order.service_contract_abbreviation if order else False
            record.agreement_sub_type_value = order.service_contract_sub_type_value if order else False
            for field_name in record._AGREEMENT_SNAPSHOT:
                record['agreement_' + field_name] = (
                    order['service_contract_' + field_name] if order else False)

