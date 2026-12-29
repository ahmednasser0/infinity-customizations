def migrate(cr, version):
    """Note down, before this version's groups are loaded, what each user
    may do in Projects today - the post-migrate gives them the Infinity role
    that matches.

    It has to be read now. Once the new groups are loaded, the Technical
    Report User group - which 1.31 gave every internal user - implies
    Project User, and every internal user would read as one.
    """
    cr.execute("DROP TABLE IF EXISTS infinity_role_snapshot")
    cr.execute("""
        CREATE TABLE infinity_role_snapshot (uid integer PRIMARY KEY, role varchar)
    """)
    cr.execute("""
        WITH RECURSIVE implied(gid, hid) AS (
            SELECT gid, gid FROM res_groups_users_rel
            UNION
            SELECT implied.gid, rel.hid
              FROM implied JOIN res_groups_implied_rel rel ON rel.gid = implied.hid
        ),
        effective AS (
            SELECT DISTINCT ur.uid, implied.hid AS gid
              FROM res_groups_users_rel ur JOIN implied ON implied.gid = ur.gid
        ),
        named AS (
            SELECT res_id AS gid, name FROM ir_model_data
             WHERE model = 'res.groups' AND (
                   (module = 'project' AND name IN ('group_project_manager', 'group_project_user'))
                OR (module = 'infinity' AND name = 'group_technical_report_admin'))
        )
        INSERT INTO infinity_role_snapshot (uid, role)
        SELECT u.id,
               CASE WHEN bool_or(n.name = 'group_technical_report_admin') THEN 'admin'
                    WHEN bool_or(n.name = 'group_project_manager') THEN 'dispatcher'
                    WHEN bool_or(n.name = 'group_project_user') THEN 'user'
                    ELSE NULL END
          FROM res_users u
          LEFT JOIN effective e ON e.uid = u.id
          LEFT JOIN named n ON n.gid = e.gid
         WHERE u.share IS NOT TRUE
         GROUP BY u.id
    """)
