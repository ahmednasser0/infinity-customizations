from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    # Lists Service Contracts by their Contract Type's SLA Sub Type.
    service_contract_id = fields.Many2one(
        'infinity.service.contract',
        string='SLA Sub Type',
    )

    # The whole Service Contract, copied onto this order. These are NOT
    # related fields: picking a contract above fills them in once, and from
    # then on they belong to this order alone - editing them here never
    # touches the contract, nor any other order pointing at it. Picking a
    # different contract refills them from that one.
    #
    # That is what compute + store=True + readonly=False buys: the compute
    # acts as a fill-in whenever service_contract_id changes, and the value
    # stays editable in between. The checkboxes leave readonly=False off, so
    # they are filled the same way but cannot be edited by hand.

    # Snapshot source: sale.order field -> path from the Service Contract.
    _CONTRACT_SNAPSHOT = {
        'service_contract_machine_serial_number': 'machine_serial_number',
        'service_contract_it_serial_number': 'it_serial_number',
        'service_contract_machine_model': 'machine_model',
        'service_contract_manufacturer': 'manufacturer',
        'service_contract_paper_size': 'paper_size',
        'service_contract_consumables_including_image_unit':
            'consumables_including_image_unit',
        'service_contract_included_copies': 'included_copies',
        'service_contract_from_date': 'from_date',
        'service_contract_to_date': 'to_date',
        'service_contract_sla': 'sla',
        'service_contract_sla_unit': 'sla_unit',
        'service_contract_min_number_of_copies': 'min_number_of_copies',
        'service_contract_max_number_of_copies': 'max_number_of_copies',
        'service_contract_volume': 'volume',
        'service_contract_limited_rv_visits': 'limited_rv_visits',
        'service_contract_limited_pm_visits': 'limited_pm_visits',
        'service_contract_limited_em_visits': 'limited_em_visits',
        'service_contract_hours': 'hours',
    }

    @api.depends('service_contract_id', 'order_line.product_id',
                 'order_line.engine_product_id', 'machine_lot_id')
    def _compute_from_service_contract(self):
        for order in self:
            contract = order.service_contract_id
            # The IT Serial Numbers are the order's to say only while it is a
            # quotation: once confirmed they are what goes out on the
            # delivery, and a contract changed afterwards does not change
            # them. See write() below.
            frozen = order._infinity_it_serials_frozen()
            if contract:
                for order_field, path in order._CONTRACT_SNAPSHOT.items():
                    if frozen and order_field == 'service_contract_it_serial_number':
                        order[order_field] = order[order_field]
                        continue
                    value = contract
                    for step in path.split('.'):
                        value = value[step] if value else False
                    order[order_field] = value
            # Nothing to copy from leaves the snapshot alone: what was taken
            # is this order's own data, and a recompute must never be what
            # empties it.

            # The machine's own serial beats the contract's copy of it: the
            # contract is typed by hand, this is read off the thing sold.
            serial = order._engine_serial_number()
            if serial:
                order.service_contract_machine_serial_number = serial

            # And the machine itself, for the same reason. A kit on the
            # lines is the thing actually being sold, and the component
            # ticked Engine on it is what the model and the make are
            # answered from - so they appear as soon as the kit is put on
            # the order, with no contract picked and no serial chosen yet.
            #
            # Each is taken only where the Engine has an answer. A kit
            # whose Engine was never filled in must not blank what the
            # contract said, or what somebody typed here.
            engine = order._engine_product()
            if engine.infinity_machine_model:
                order.service_contract_machine_model = \
                    engine.infinity_machine_model
            if engine.infinity_manufacturer:
                order.service_contract_manufacturer = \
                    engine.infinity_manufacturer

    # Who the machine is actually going to, where that is not the customer
    # the order was raised for - a dealer buying on somebody's behalf, say.
    # Prefixed because sale.order is a model plenty of things extend.
    #
    # Not required, at either level. The field went in once before with
    # required="1" on the view and came straight back out again: the builds
    # that carried it failed their tests, and the ones without it passed.
    # Odoo's own tests fill core forms through odoo.tests.Form, which
    # enforces a view-level required, so a demand added here is a demand
    # made of every other module's tests. It goes back in on its own first,
    # and the demand follows once this much is known to build.
    infinity_end_customer_id = fields.Many2one(
        'res.partner', string='End Customer', index='btree_not_null')

    # The Technical Report this order was quoted from, where it was. One
    # report can end up with several: the first for what was asked for, and
    # another for each part asked for after an earlier one was confirmed.
    infinity_technical_report_id = fields.Many2one(
        'infinity.technical.report', string='Technical Report',
        ondelete='set null', index='btree_not_null', copy=False)

    # --- The machine that was sold ---------------------------------------
    # Which serial went out is chosen on the line that sells the machine,
    # beside the product it belongs to. The order only reports it: with one
    # machine to an order there is one serial to report, and it is the first
    # line that names one.
    machine_lot_id = fields.Many2one(
        'stock.lot', string='Printing Serial Number',
        compute='_compute_machine_lot_id', store=True, readonly=True)

    @api.depends('order_line.machine_lot_id')
    def _compute_machine_lot_id(self):
        for order in self:
            chosen = order.order_line.mapped('machine_lot_id')
            order.machine_lot_id = chosen[:1]

    def _engine_serial_number(self):
        """The serial of the machine on this order, as the lines have it."""
        self.ensure_one()
        return self.machine_lot_id.name or ''

    def _engine_product(self):
        """The machine on this order whose model and make are known.

        The line works out its machine from what it sells: a kit answers
        with the component ticked Engine, and anything that is not a kit
        answers with itself - a toner and an installation service included.
        So the first line is not necessarily the machine. Taking it, as
        this used to, meant an order that opened with a toner line read
        its model and make off the toner, found nothing, and never looked
        at the kit on the line below.

        The order takes the first line whose machine carries a model or a
        make on its Machine tab, which is the one that can answer. Nothing,
        where no line can.
        """
        self.ensure_one()
        return self.order_line.mapped('engine_product_id').filtered(
            lambda machine: machine.infinity_machine_model
            or machine.infinity_manufacturer)[:1]

    # --- Contract Type identity ------------------------------------------
    # These name the contract type rather than set this order's terms, so
    # there is nothing here to keep a copy of: they are read straight off
    # the chosen contract on every read. Stored, they were only ever a
    # chance to hold nothing - which is exactly what they came to hold.
    service_contract_full_name = fields.Selection(
        related='service_contract_id.contract_type_abbreviation',
        string='Full Name', readonly=True)
    service_contract_abbreviation = fields.Selection(
        related='service_contract_id.contract_type_name',
        string='Abbreviation', readonly=True)
    service_contract_sub_type_value = fields.Char(
        related='service_contract_id.contract_type_sla_sub_type',
        string='SLA Sub Type Value', readonly=True)

    # --- This order's own copy of the contract terms (editable) ---
    # Named apart from machine_lot_id, which is the serial the lines
    # actually chose and the one this order goes out under. Both sat on the
    # same form page under the same words, and since 0.59 they are not even
    # equals any more - the line's choice is what the report believes.
    service_contract_machine_serial_number = fields.Char(
        string='Contract Printing Serial Number',
        compute='_compute_from_service_contract', store=True, readonly=False)
    service_contract_it_serial_number = fields.Text(
        string='IT Serial Number',
        compute='_compute_from_service_contract', store=True, readonly=False)
    # The machine the contract is for, as the contract answers it: off the
    # component ticked Engine on the Sales Kit where there is one, and typed
    # on the contract where there is not. Taken rather than related, like
    # everything else here, so an order can be corrected without rewriting
    # the contract and every other order on it.
    #
    # Text, because a machine is regularly more than one line of writing.
    service_contract_machine_model = fields.Text(
        string='Machine Model',
        compute='_compute_from_service_contract', store=True, readonly=False)
    service_contract_manufacturer = fields.Text(
        string='Manufacturer',
        compute='_compute_from_service_contract', store=True, readonly=False)
    service_contract_from_date = fields.Date(
        string='From Date',
        compute='_compute_from_service_contract', store=True, readonly=False)
    service_contract_to_date = fields.Date(
        string='To Date',
        compute='_compute_from_service_contract', store=True, readonly=False)
    service_contract_sla = fields.Float(
        string='SLA',
        compute='_compute_from_service_contract', store=True, readonly=False)
    service_contract_sla_unit = fields.Selection([
        ('hours', 'Hours'),
        ('days', 'Days'),
    ], string='SLA Unit',
        compute='_compute_from_service_contract', store=True, readonly=False)
    service_contract_min_number_of_copies = fields.Integer(
        string='Min Number of Copies',
        compute='_compute_from_service_contract', store=True, readonly=False)
    service_contract_max_number_of_copies = fields.Integer(
        string='Max Number of Copies',
        compute='_compute_from_service_contract', store=True, readonly=False)
    service_contract_paper_size = fields.Selection([
        ('a3', 'A3'),
        ('a4', 'A4'),
    ], string='Paper Size',
        compute='_compute_from_service_contract', store=True, readonly=False)
    service_contract_volume = fields.Integer(
        string='Volume',
        compute='_compute_from_service_contract', store=True, readonly=False)
    service_contract_limited_rv_visits = fields.Integer(
        string='Limited RV Visits',
        compute='_compute_from_service_contract', store=True, readonly=False)
    service_contract_limited_pm_visits = fields.Integer(
        string='Limited PM Visits',
        compute='_compute_from_service_contract', store=True, readonly=False)
    service_contract_limited_em_visits = fields.Integer(
        string='Limited EM Visits',
        compute='_compute_from_service_contract', store=True, readonly=False)
    service_contract_hours = fields.Float(
        string='Hours',
        compute='_compute_from_service_contract', store=True, readonly=False)

    # --- What the contract includes -------------------------------------
    # Read straight off the contract, not copied onto the order. Nobody edits
    # these here, so a copy has nothing to protect - and a copy is taken once,
    # when the contract is picked, which is how an order came to sit on eleven
    # blank boxes and the Agreement behind it had nothing to show.
    service_contract_unlimited_em_visits = fields.Boolean(
        related='service_contract_id.unlimited_em_visits',
        string='Unlimited EM Visits', readonly=True)
    service_contract_spare_parts = fields.Boolean(
        related='service_contract_id.spare_parts',
        string='Spare Parts', readonly=True)
    service_contract_pm_parts = fields.Boolean(
        related='service_contract_id.pm_parts',
        string='PM Parts', readonly=True)
    # Taken from the contract and then this order's own, the way the
    # dates and the serials are. The others on this list stay related,
    # which is why they cannot be edited: a related field writes back to
    # what it is related to, so ticking it here would change the contract
    # itself, and every other order on that contract with it.
    # Asked for only once the box above is ticked - see the view.
    service_contract_included_copies = fields.Integer(
        string='Included Copies',
        compute='_compute_from_service_contract', store=True, readonly=False)
    service_contract_consumables_including_image_unit = fields.Boolean(
        string='Consumables Including Image Unit',
        compute='_compute_from_service_contract', store=True, readonly=False)
    service_contract_consumables_excluding_image_unit = fields.Boolean(
        related='service_contract_id.consumables_excluding_image_unit',
        string='Consumables Excluding Image Unit', readonly=True)
    service_contract_plain_media = fields.Boolean(
        related='service_contract_id.plain_media',
        string='Plain Media', readonly=True)
    service_contract_pre_printed_media = fields.Boolean(
        related='service_contract_id.pre_printed_media',
        string='Pre-Printed Media', readonly=True)
    service_contract_operators = fields.Boolean(
        related='service_contract_id.operators',
        string='Operators', readonly=True)
    service_contract_owned_machines = fields.Boolean(
        related='service_contract_id.owned_machines',
        string='Owned Machines', readonly=True)
    service_contract_site = fields.Boolean(
        related='service_contract_id.site',
        string='Site', readonly=True)
    service_contract_machines_rent = fields.Boolean(
        related='service_contract_id.machines_rent',
        string='Machines Rent', readonly=True)

    @api.constrains('service_contract_from_date', 'service_contract_to_date')
    def _check_service_contract_dates(self):
        for order in self:
            start, end = order.service_contract_from_date, order.service_contract_to_date
            if start and end and start > end:
                raise ValidationError(_(
                    'From Date (%(from_date)s) must come before To Date (%(to_date)s).',
                    from_date=start,
                    to_date=end,
                ))

    @api.constrains('service_contract_min_number_of_copies',
                    'service_contract_max_number_of_copies')
    def _check_service_contract_number_of_copies(self):
        for order in self:
            minimum = order.service_contract_min_number_of_copies
            maximum = order.service_contract_max_number_of_copies
            if minimum > maximum:
                raise ValidationError(_(
                    'Min Number of Copies (%(minimum)s) cannot be greater than '
                    'Max Number of Copies (%(maximum)s).',
                    minimum=minimum,
                    maximum=maximum,
                ))


    def _infinity_it_serials_frozen(self):
        """Whether this order's IT Serial Numbers are settled: it has been
        confirmed into a sales order."""
        self.ensure_one()
        return self.state in ('sale', 'done')

    def write(self, vals):
        if ('service_contract_it_serial_number' in vals and not self.env.su
                and any(order._infinity_it_serials_frozen() for order in self)):
            raise UserError(_(
                'The IT Serial Numbers cannot be changed once the quotation '
                'is confirmed: they are what goes out on the delivery.'))
        return super().write(vals)

    # --- Every printed version, in the chatter ------------------------------
    # Printed from its Print button, a quotation leaves the PDF in its
    # chatter - once per version: printed again unchanged, it adds nothing;
    # changed and printed, it adds the new one beside the old. "Changed" is
    # read off the order and its lines having been written to since the
    # copy before. The marker is written straight to the table: written the
    # ordinary way it would itself count as a change, and every print would
    # look like a new version.
    infinity_print_signature = fields.Char(
        string='Last Printed Version', copy=False, readonly=True)

    def _infinity_print_fingerprint(self):
        self.ensure_one()
        stamps = [self.write_date] + self.order_line.mapped('write_date')
        return '%s|%s|%s' % (max(filter(None, stamps), default=''),
                             len(self.order_line), self.amount_total)

    def _infinity_keep_printed(self, report, printed):
        """Post `printed` - {order id: PDF bytes} - in each order's chatter,
        where the order has changed since the copy posted before."""
        Attachment = self.env['ir.attachment'].sudo()
        for order in self.sudo():
            content = printed.get(order.id)
            if not content or order.infinity_print_signature == order._infinity_print_fingerprint():
                continue
            stamp = fields.Datetime.context_timestamp(
                order.with_user(self.env.user), fields.Datetime.now())
            label = _('Quotation') if order.state in ('draft', 'sent') else _('Order')
            attachment = Attachment.create({
                'name': '%s - %s (%s).pdf' % (label, order.name, stamp.strftime('%Y-%m-%d %H:%M')),
                'raw': content,
                'mimetype': 'application/pdf',
                'res_model': 'sale.order',
                'res_id': order.id,
            })
            order.message_post(
                body=_('%(label)s printed: this is the version printed on %(when)s.',
                       label=label, when=stamp.strftime('%Y-%m-%d %H:%M')),
                attachment_ids=attachment.ids,
                author_id=self.env.user.partner_id.id,
                message_type='comment', subtype_xmlid='mail.mt_note')
            # after the post, which may itself touch the order
            self.env.flush_all()
            order.invalidate_recordset(['write_date'])
            self.env.cr.execute(
                "UPDATE sale_order SET infinity_print_signature = %s WHERE id = %s",
                (order._infinity_print_fingerprint(), order.id))
            order.invalidate_recordset(['infinity_print_signature'])

class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    # The machine this line sells, where it sells one. A kit resolves to the
    # component ticked Engine on its Bill of Materials; anything else is the
    # machine itself. It is what the serial below has to be a serial of, and
    # what keeps the list of serials to that machine's own.
    engine_product_id = fields.Many2one(
        'product.product', string='Machine',
        compute='_compute_engine_product_id', store=True, readonly=True)

    @api.depends('product_id')
    def _compute_engine_product_id(self):
        for line in self:
            line.engine_product_id = line._infinity_engine_product()

    # The requested spare part this line was quoted from, where it was.
    # Without it a change to a part could only be matched back by product,
    # which is a guess the moment the same product is asked for twice.
    infinity_spare_line_id = fields.Many2one(
        'infinity.technical.report.spare.requested',
        string='Requested Spare Part', ondelete='set null', index='btree_not_null',
        copy=False)

    # Which one of that machine went out. One serial to the product's name
    # needs no asking and is filled in; several and the choice is the
    # seller's, which is what this is for.
    machine_lot_id = fields.Many2one(
        'stock.lot', string='Printing Serial Number',
        domain="[('product_id', '=', engine_product_id)]",
        compute='_compute_machine_lot_id', store=True, readonly=False)

    # Once the machine has gone out, its serial is a matter of record.
    # Nothing here may change it, and the field is closed on the form.
    machine_lot_locked = fields.Boolean(
        string='Machine Delivered', compute='_compute_machine_lot_locked')

    @api.depends('move_ids.state')
    def _compute_machine_lot_locked(self):
        for line in self:
            line.machine_lot_locked = any(
                move.state == 'done' for move in line.move_ids)

    @api.depends('engine_product_id')
    def _compute_machine_lot_id(self):
        for line in self:
            if line.machine_lot_locked:
                continue
            product = line.engine_product_id
            if not product:
                line.machine_lot_id = False
                continue
            # a choice already made for this machine is left alone
            if line.machine_lot_id.product_id == product:
                continue
            free = line._infinity_free_lots(product)
            line.machine_lot_id = free if len(free) == 1 else False

    def _infinity_free_lots(self, product, limit=2):
        """That machine's serials that are nobody else's.

        The same two rules the check below applies: a serial promised on
        another order and not yet gone is spoken for, and one that was
        delivered and never came back is gone for good. What is left - never
        sold, or sold and returned - is free to fill in here.
        """
        taken = self.search([
            ('machine_lot_id.product_id', '=', product.id),
            ('state', '!=', 'cancel'),
            ('id', '!=', self._origin.id or 0),
        ])
        promised = taken.filtered(
            lambda other: not other.machine_lot_locked).machine_lot_id
        gone = (taken.machine_lot_id - promised).filtered(
            lambda lot: not self._infinity_lot_on_hand(lot))
        return self.env['stock.lot'].search([
            ('product_id', '=', product.id),
            ('id', 'not in', (promised | gone).ids),
        ], limit=limit)

    def write(self, vals):
        """A serial changed after the order was confirmed goes straight out
        to the delivery, rather than waiting for stock to be reserved again.

        Changing it on a confirmed order is changing which machine this
        customer is to be sent, and the picker is the one who needs to know.
        Clearing it says no machine is promised yet, so the one that was
        promised comes back off the delivery.
        """
        if 'machine_lot_id' in vals:
            wanted = vals['machine_lot_id'] or False
            shut = self.filtered(
                lambda line: line.machine_lot_locked
                and (line.machine_lot_id.id or False) != wanted)
            if shut:
                raise UserError(_(
                    'The machine on %(order)s has already been delivered. '
                    'Its serial number cannot be changed.',
                    order=shut[0].order_id.name))

        letting_go = {
            line.id: line.machine_lot_id for line in self
        } if 'machine_lot_id' in vals else {}

        result = super().write(vals)

        for line in self if letting_go else self.browse():
            if line.machine_lot_id:
                line.move_ids._infinity_apply_machine_lot()
            else:
                line.move_ids._infinity_clear_machine_lot(
                    letting_go.get(line.id))
        return result

    @api.constrains('machine_lot_id')
    def _check_machine_lot_used_once(self):
        """A machine is in one place at a time, and is sold from where it is.

        What is refused is the serial being used again while that machine is
        somebody else's, not the product being sold again: the same product
        can be sold as often as there are machines of it, each under its own
        number.

        Two ways a serial comes free. A cancelled order never sent the
        machine anywhere. And a machine that went out and came back - a
        return - is in the warehouse again, so it can be sold again; being
        back in stock is what says so, not what the old order still reads.
        """
        for line in self:
            lot = line.machine_lot_id
            if not lot:
                continue
            others = self.search([
                ('machine_lot_id', '=', lot.id),
                ('id', '!=', line.id),
                ('state', '!=', 'cancel'),
            ])
            if not others:
                continue

            # still promised to somebody and not yet gone: that machine is
            # spoken for, whatever the warehouse says
            promised = others.filtered(lambda other: not other.machine_lot_locked)
            if promised:
                raise ValidationError(_(
                    'Serial number "%(serial)s" is already promised on '
                    '%(order)s. Pick another serial number for this '
                    'machine.',
                    serial=lot.name,
                    order=promised[0].order_id.name))

            # every other order has had it delivered - so this is only
            # allowed if the machine has since come back to us
            if not line._infinity_lot_on_hand(lot):
                raise ValidationError(_(
                    'Serial number "%(serial)s" was delivered on %(order)s '
                    'and has not come back. Pick another serial number for '
                    'this machine.',
                    serial=lot.name,
                    order=others[0].order_id.name))

    def _infinity_lot_on_hand(self, lot):
        """Is that machine in our own warehouse right now?

        Counted off the quants in internal locations: a machine sitting at a
        customer is in a customer location and does not count, and one that
        came back on a return is in stock again and does.
        """
        quants = lot.quant_ids.filtered(
            lambda quant: quant.location_id.usage == 'internal')
        return sum(quants.mapped('quantity')) > 0

    def _infinity_engine_product(self):
        """The product on this line that carries the machine's serial.

        A kit resolves to whichever of its components is ticked Engine; a kit
        with none ticked names no machine at all, rather than the first
        component or the kit itself. Anything that is not a kit is the
        machine itself.
        """
        self.ensure_one()
        product = self.product_id
        if not product:
            return self.env['product.product']

        Bom = self.env.get('mrp.bom')
        if Bom is None:
            return product

        found = Bom._bom_find(product, company_id=self.company_id.id,
                              bom_type='phantom')
        bom = found.get(product)
        if not bom:
            return product
        return bom.bom_line_ids.filtered('engine')[:1].product_id
