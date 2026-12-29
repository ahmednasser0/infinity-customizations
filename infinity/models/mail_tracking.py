# Every field a person can change is tracked in the chatter, not only the
# ones a module happened to mark with tracking=. Put on project.task and on
# infinity.technical.report, by their own _track_get_fields - written on
# each model rather than as a mixin, because a mixin listed after the model
# lands behind mail.thread's method and is never called.
#
# Only what Odoo's tracking can show as old -> new: text, numbers, dates,
# yes/no, choices, links to one record or several. Rich text and pictures
# it cannot show, and the models log those themselves (the task's
# Description, the report's diagnosis and signatures). Lists of lines - the
# task's timesheets, the report's spare parts - are logged by the lines.
#
# Left out: what the system works out by itself (a computed field nobody
# can type in), and the bookkeeping every record carries.

_TRACKABLE = {'integer', 'float', 'char', 'text', 'datetime', 'monetary', 'date',
              'boolean', 'selection', 'many2one', 'many2many'}
_NOT_TRACKED = {'id', 'display_name', 'create_date', 'create_uid', 'write_date',
                'write_uid', 'sequence', 'color', 'access_token',
                'date_last_stage_update', 'personal_stage_type_ids',
                'personal_stage_id', 'displayed_image_id'}


def infinity_track_fields(model, names):
    """`names` - the fields a model tracks - with every editable one added."""
    names = set(names)
    for name, field in model._fields.items():
        if (name in _NOT_TRACKED or name.startswith(('message_', 'activity_', 'website_', 'rating_'))
                or not field.store or field.type not in _TRACKABLE
                or (field.compute and field.readonly)
                or (field.related and field.readonly)):
            continue
        names.add(name)
    return names


def infinity_track_sequence(sequence):
    """A field nobody marked has no tracking sequence at all - None - and the
    chatter sorts by it: placed with the unmarked ones instead."""
    return 100 if sequence is None or sequence is False else sequence
