import logging


_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute(
        """
        UPDATE crm_lead AS lead
           SET agency_status = CASE stage_data.name
               WHEN 'stage_agency_new' THEN 'new'
               WHEN 'stage_agency_to_qualify' THEN 'to_qualify'
               WHEN 'stage_agency_qualified' THEN 'qualified'
               WHEN 'stage_agency_non_qualified' THEN 'non_qualified'
               WHEN 'stage_agency_principle' THEN 'agreement'
               WHEN 'stage_agency_documents' THEN 'documents'
               WHEN 'stage_agency_adv' THEN 'adv'
               WHEN 'stage_agency_complement' THEN 'complement'
               WHEN 'stage_agency_complete' THEN 'complete'
               WHEN 'stage_agency_next' THEN 'next'
               WHEN 'stage_agency_final' THEN 'trained'
               WHEN 'stage_agency_active' THEN 'active'
               ELSE 'new'
           END
          FROM ir_model_data AS stage_data
         WHERE stage_data.module = 'agency_opening'
           AND stage_data.model = 'crm.stage'
           AND stage_data.res_id = lead.stage_id
           AND lead.is_agency_opening
           AND lead.agency_status NOT IN (
               'new', 'to_qualify', 'qualified', 'non_qualified',
               'agreement', 'documents', 'adv', 'complement',
               'complete', 'next', 'trained', 'active'
           )
        """
    )
    _logger.info("Migrated %s lead(s) with obsolete agency statuses.", cr.rowcount)
