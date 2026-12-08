from odoo import api, models
from odoo.exceptions import ValidationError

from .project_task_type import _like_literal

# The stages a project itself moves through - Project Stages in the
# settings - as opposed to the stages its tasks move through, which are
# project_task_type.py's. The same rule holds for both: one column of each
# name.
#
# A project stage can belong to one company or to none, and one that
# belongs to none shows to every company. So two stages clash when their
# names match and they can be seen together: the same company, or either
# of them for every company.


class ProjectProjectStage(models.Model):
    _inherit = 'project.project.stage'

    def _infinity_clash_domain(self, name, company_id):
        """Active project stages called `name` seen together with one of
        `company_id` (False: every company)."""
        domain = [('name', '=ilike', _like_literal(name))]
        if company_id:
            domain.append(('company_id', 'in', [company_id, False]))
        return domain

    def _infinity_twin(self):
        """The older stage this one repeats, of the very same company."""
        self.ensure_one()
        name = (self.name or '').strip()
        if not name:
            return self.browse()
        return self.search([
            ('id', '<', self.id),
            ('company_id', '=', self.company_id.id),
            ('name', '=ilike', _like_literal(name)),
        ], order='id', limit=1)

    @api.model_create_multi
    def create(self, vals_list):
        """A stage asked for under a name there already is gives back that
        one - from the + of the projects board or from the Stages menu -
        and two of one name in the same call come back as the same stage.

        Only a stage of the very same company is given back: one asked for
        every company is not the one a single company has. A clash of that
        kind is refused by the check below instead, with the reason.

        Module data is left alone, as for task stages.
        """
        if self.env.context.get('install_mode'):
            return super().create(vals_list)
        default_company = self.env.context.get('default_company_id') or False
        placed, fresh, in_batch = [], [], {}
        for vals in vals_list:
            name = (vals.get('name') or '').strip()
            if name and vals.get('active', True):
                company = vals.get('company_id', default_company) or False
                key = (name.casefold(), company)
                twin = self.search([
                    ('company_id', '=', company),
                    ('name', '=ilike', _like_literal(name)),
                ], order='id', limit=1)
                if twin:
                    placed.append(twin)
                    continue
                if key in in_batch:
                    placed.append(in_batch[key])
                    continue
                in_batch[key] = len(fresh)
            placed.append(len(fresh))
            fresh.append(vals)
        made = super().create(fresh) if fresh else self.browse()
        return self.browse([
            made[slot].id if isinstance(slot, int) else slot.id
            for slot in placed
        ])

    @api.constrains('name', 'active', 'company_id')
    def _infinity_check_unique_name(self):
        """No two project stages of one name on the same board.

        Catches renaming a stage to a name another has, bringing back an
        archived one whose name has been taken since, and moving a stage
        to a company - or to every company - where its name is taken.
        """
        if self.env.context.get('install_mode'):
            return
        for stage in self:
            name = (stage.name or '').strip()
            if not name or not stage.active:
                continue
            other = self.search(
                [('id', '!=', stage.id)]
                + self._infinity_clash_domain(name, stage.company_id.id),
                limit=1)
            if other:
                raise ValidationError(self.env._(
                    'There is already a project stage called "%(name)s"%(where)s. '
                    'Two project stages cannot have the same name - use the '
                    'one there is, or give this one a different name.',
                    name=other.name,
                    where=(self.env._(' (%s)', other.company_id.name)
                           if other.company_id else ''),
                ))
