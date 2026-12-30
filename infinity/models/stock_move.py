from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import UserError

# Deliveries that are over with are never touched: what went out went out.
_OPEN = ('draft', 'waiting', 'confirmed', 'partially_available', 'assigned')


class StockMove(models.Model):
    _inherit = 'stock.move'

    # --- Where a contract-material entry is posted --------------------------
    # Odoo posts every stock entry to the company's Stock Journal, and writes
    # it into the entry itself:
    #
    #     'journal_id': company.account_stock_journal_id.id,
    #
    # inside stock_account's _create_account_move. Copying that method to
    # change one line would leave this module carrying Odoo's valuation code
    # through every upgrade. Instead the moves are sorted before it runs,
    # and the contract-material ones are handed over with a note in the
    # context saying which journal to use in place of the Stock Journal.
    # account.move.create reads the note - see models/account_move.py.

    def _infinity_is_contract_material(self):
        """Whether this move is an Issue Contract Materials one.

        A move under the operation type chosen for Contract Materials, or
        the return of one - a return under a different operation type is
        still that transfer being undone, and its entry belongs beside the
        one it reverses.
        """
        self.ensure_one()
        kind = self.company_id.infinity_consumption_picking_type_id
        if not kind:
            return False
        returned = self.origin_returned_move_id
        return self.picking_type_id == kind or bool(
            returned and returned.picking_type_id == kind)

    def _infinity_contract_journal(self):
        """The journal this move's entry goes to, if it is one of ours.

        Nothing where no journal has been chosen.
        """
        self.ensure_one()
        journal = self.company_id.infinity_consumption_journal_id
        if journal and self._infinity_is_contract_material():
            return journal
        return self.env['account.journal']

    # --- The project on a contract-material entry ---------------------------
    # The parts are issued from a Technical Report, and that report's
    # project is what they were used on, so it is what their cost is
    # charged to: the entry's expense line carries the project's analytic
    # accounts - every plan the project has one in, the way Odoo takes them
    # off a project anywhere else. The stock line does not: stock is stock
    # whichever project it is waiting for.
    #
    # A return carries them too, on its own expense line, so that bringing
    # a part back takes its cost off the project it was charged to.
    #
    # Not where the operation type has Analytic Costs ticked. Odoo then
    # charges the project itself, from the transfer, and doing it here as
    # well would charge it twice.

    def _infinity_contract_project(self):
        """The project this move's parts were issued for."""
        self.ensure_one()
        returned = self.origin_returned_move_id
        line = self.infinity_spare_line_id or returned.infinity_spare_line_id
        project = line.report_id.task_project_id
        if project:
            return project
        field = self.env['infinity.technical.report']._picking_project_field()
        if field:
            return self.picking_id[field] or returned.picking_id[field]
        return self.env['project.project']

    def _infinity_contract_analytics(self):
        """The analytic distribution for this move's entry, or nothing."""
        self.ensure_one()
        if not self._infinity_is_contract_material():
            return {}
        if 'analytic_costs' in self.picking_type_id._fields and self.picking_type_id.analytic_costs:
            return {}
        # read as superuser: whoever validates the transfer need not be
        # able to open the report or the project's analytic accounts
        project = self.sudo()._infinity_contract_project()
        return project._get_analytic_distribution() if project else {}

    def _get_account_move_line_vals(self):
        vals_list = super()._get_account_move_line_vals()
        distribution = self._infinity_contract_analytics()
        if not distribution:
            return vals_list
        stock_account = self.product_id._get_product_accounts()['stock_valuation']
        for vals in vals_list:
            if vals.get('account_id') != stock_account.id and not vals.get('analytic_distribution'):
                vals['analytic_distribution'] = dict(distribution)
        return vals_list

    def _create_account_move(self):
        groups = defaultdict(lambda: self.env['stock.move'])
        for move in self:
            groups[move._infinity_contract_journal()] |= move
        account_moves = self.env['account.move']
        for journal, moves in groups.items():
            if journal:
                moves = moves.with_context(infinity_stock_journal=(
                    journal.company_id.account_stock_journal_id.id,
                    journal.id))
            account_moves |= super(StockMove, moves)._create_account_move()
        return account_moves

    # The requested spare part this move sends out, where it was raised from
    # a Technical Report. Matching back by product would be a guess the
    # moment the same product is asked for twice, and it is what stops a
    # part going out a second time on the next press of the button.
    infinity_spare_line_id = fields.Many2one(
        'infinity.technical.report.spare.requested',
        string='Requested Spare Part', ondelete='set null',
        index='btree_not_null', copy=False)

    # True once the machine this move is part of has gone out on any of the
    # transfers the order raised. A delivery in several steps - pick, then
    # quality control, then ship - is one machine leaving, not three, so
    # validating the first step settles the serial for all of them.
    infinity_serial_settled = fields.Boolean(
        string='Serial Settled', compute='_compute_infinity_serial_settled')

    @api.depends('sale_line_id.machine_lot_id', 'sale_line_id.move_ids.state')
    def _compute_infinity_serial_settled(self):
        for move in self:
            line = move.sale_line_id
            move.infinity_serial_settled = bool(
                line and line.machine_lot_id
                and any(other.state == 'done' for other in line.move_ids))

    # The machine's IT Serial Numbers, from the contract on the order, on the
    # move that sends the machine - the one that carries its Printing
    # Serial Number, the way that serial reaches the delivery. They are the
    # numbers IT stuck on the machine, not a lot Odoo keeps stock of, so
    # they sit beside the Lot/Serial rather than in it: filled in by the
    # system, closed to typing, and kept as they were once the move is done.
    #
    # The machine move is the one for the line's machine (the Engine of a
    # kit), on the order line the machine is sold on: the one whose serial
    # was chosen, or else the order's machine - the one Machine Model and
    # Manufacturer are read off. A toner on the same order is a line that
    # "is its own machine" too, and is not the one.
    infinity_it_serial_number = fields.Text(
        string='IT Serial Number', compute='_compute_infinity_it_serial_number',
        store=True, readonly=True, copy=False)

    @api.depends('state', 'product_id', 'sale_line_id', 'sale_line_id.engine_product_id',
                 'sale_line_id.machine_lot_id',
                 'sale_line_id.order_id.service_contract_it_serial_number')
    def _compute_infinity_it_serial_number(self):
        for move in self:
            if move.state == 'done' and move.infinity_it_serial_number:
                # what went out went out
                move.infinity_it_serial_number = move.infinity_it_serial_number
                continue
            move.infinity_it_serial_number = (
                move._infinity_is_machine_move()
                and (move.sale_line_id.order_id.service_contract_it_serial_number or '').strip()
                or False)

    def _infinity_is_machine_move(self):
        """Whether this move sends out the machine its order sells."""
        self.ensure_one()
        line = self.sale_line_id
        machine = line.engine_product_id
        if not machine or self.product_id != machine:
            return False
        return bool(line.machine_lot_id) or machine == line.order_id._engine_product()

    # Which machine goes out is the order's to say. A move carrying a serial
    # chosen there is closed on the transfer from the start, not only once
    # something has been validated: the two must not be able to disagree.
    infinity_serial_locked = fields.Boolean(
        string='Serial Locked', compute='_compute_infinity_serial_locked')

    @api.depends('sale_line_id.machine_lot_id', 'infinity_serial_settled')
    def _compute_infinity_serial_locked(self):
        for move in self:
            move.infinity_serial_locked = bool(
                move.infinity_serial_settled
                or (move.sale_line_id and move.sale_line_id.machine_lot_id))

    def write(self, vals):
        """Refuse a serial change once the machine has left the building.

        The transfers the order raised are steps of one journey, so the
        first one validated settles which machine this is - and the steps
        still to come cannot be made to say otherwise.

        This module's own writes pass through: they are what puts the sold
        serial here in the first place, and they never touch a settled move.
        """
        if 'lot_ids' in vals and not self.env.context.get('infinity_serial_sync'):
            shut = self.filtered('infinity_serial_locked')
            if shut:
                raise UserError(_(
                    'The serial number of the machine on %(order)s is set on '
                    'the order, not on %(transfer)s. Change it there.',
                    order=shut[0].sale_line_id.order_id.name,
                    transfer=shut[0].picking_id.name or _('this transfer')))
        return super().write(vals)

    def _action_assign(self, *args, **kwargs):
        """Put the serial the order chose onto the delivery.

        Which machine goes to this customer is settled when it is sold, not
        when it is picked. Odoo reserves stock here, so this is the moment
        it has just made its own choice of serial - and the moment to say
        which one was actually sold.
        """
        result = super()._action_assign(*args, **kwargs)
        self._infinity_apply_machine_lot()
        return result

    def _infinity_apply_machine_lot(self):
        """Write the sold serial onto the delivery, over Odoo's own pick.

        The move's own lot_ids is written rather than the lines beneath it:
        that field exists for this, and its inverse moves the reservation
        along with it. Writing on the lines instead leaves the reservation
        pointing at the serial that was let go.

        Only a move for the very product the serial belongs to is touched -
        which for a kit is the component, not the kit - and only while the
        delivery is still open.
        """
        for move in self:
            if move.state not in _OPEN or move.infinity_serial_settled:
                continue
            lot = move.sale_line_id.machine_lot_id if move.sale_line_id else None
            if not lot or lot.product_id != move.product_id:
                continue
            if move.product_id.tracking == 'none':
                continue
            if move.lot_ids == lot:
                continue
            move.with_context(infinity_serial_sync=True).lot_ids = [(6, 0, lot.ids)]

    def _infinity_clear_machine_lot(self, lot):
        """Take a serial back off the delivery when the order lets it go.

        Only the very serial the order was carrying is removed, and only
        from a transfer still open on a machine that has not gone out.
        Whatever else is on the move was put there by stock or by hand, and
        is none of this module's business.
        """
        if not lot:
            return
        for move in self:
            if move.state not in _OPEN or move.infinity_serial_settled:
                continue
            if lot not in move.lot_ids:
                continue
            move.with_context(infinity_serial_sync=True).lot_ids = [(3, lot.id)]


class StockMoveLine(models.Model):
    _inherit = 'stock.move.line'

    # The move's answer, carried down so the Detailed Operations list - a
    # view of its own, with no parent to ask - can close its serial fields.
    infinity_serial_settled = fields.Boolean(
        related='move_id.infinity_serial_settled', readonly=True)
    infinity_serial_locked = fields.Boolean(
        related='move_id.infinity_serial_locked', readonly=True)
