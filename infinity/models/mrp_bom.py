from odoo import api, fields, models


class MrpBomLine(models.Model):
    _inherit = 'mrp.bom.line'

    # Which component of a kit is the machine itself. A kit is sold as one
    # thing but is built of many, and only one of them carries the serial
    # number the service contract is about - this says which.
    engine = fields.Boolean(
        string='Engine',
        help='Tick the one component that is the machine itself. Its serial '
             'number is the one taken onto the Sales Order.')


class MrpBom(models.Model):
    _inherit = 'mrp.bom'

    # Which component was ticked last, so that the next tick knows which of
    # the two is the new one. Comparing against what is saved is not enough:
    # tick A, tick B, then tick A again, and A still looks like the saved
    # one - so it would be the tick that gets cleared, every time.
    engine_memo = fields.Char(string='Engine (technical)', copy=False)

    # --- A kit saved with no Engine -----------------------------------------
    # A Sales Kit with no component ticked Engine names no machine: the
    # order then has no serial to carry and the contract no model or make
    # to show. That is a warning and not a refusal, because a kit can be
    # saved half-built and finished later, and a kit that is not a machine
    # at all has nothing to tick.
    #
    # Said twice: on the form while it is true, so it is seen before the
    # save, and as a message once the save is done, so it is not missed by
    # whoever saves without looking.
    infinity_engine_missing = fields.Boolean(
        string='No Engine Ticked', compute='_compute_infinity_engine_missing')

    @api.depends('type', 'bom_line_ids', 'bom_line_ids.engine')
    def _compute_infinity_engine_missing(self):
        for bom in self:
            bom.infinity_engine_missing = bool(
                bom.type == 'phantom' and bom.bom_line_ids
                and not any(bom.bom_line_ids.mapped('engine')))

    def _infinity_warn_engine_missing(self):
        """Tell whoever just saved a kit that none of its components is
        ticked Engine. The save itself has gone through."""
        missing = self.filtered('infinity_engine_missing')
        if not missing:
            return
        self.env.user._bus_send('simple_notification', {
            'type': 'warning',
            'sticky': True,
            'title': self.env._('No Engine on the kit'),
            'message': self.env._(
                'Saved, but no component of %(kits)s is ticked Engine. '
                'Without it the Sales Order has no machine serial and the '
                'contract no Machine Model or Manufacturer. Tick the '
                'component that is the machine itself.',
                kits=', '.join(missing.mapped('display_name'))),
        })

    @api.model_create_multi
    def create(self, vals_list):
        boms = super().create(vals_list)
        boms._infinity_warn_engine_missing()
        return boms

    def write(self, vals):
        result = super().write(vals)
        if {'type', 'bom_line_ids'} & set(vals):
            self._infinity_warn_engine_missing()
        return result

    @api.onchange('bom_line_ids')
    def _onchange_bom_line_ids_engine(self):
        """Ticking one component unticks whichever was ticked before.

        This has to sit on the Bill of Materials rather than on the line:
        an onchange on a line returns that line alone, so clearing the tick
        on a sibling there never reaches the screen. From here the whole
        table goes back, and the tick is seen to move.
        """
        ticked = self.bom_line_ids.filtered('engine')
        if len(ticked) > 1:
            held = ticked.filtered(
                lambda line: str(line.product_id.id) == (self.engine_memo or ''))
            keep = (ticked - held)[-1:] or ticked[-1:]
            (ticked - keep).engine = False
            ticked = keep
        memo = str(ticked.product_id.id) if ticked else ''
        if memo != (self.engine_memo or ''):
            self.engine_memo = memo
