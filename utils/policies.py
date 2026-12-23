# -*- coding: utf-8 -*-
"""سياسات الحضور والرواتب بتاريخ سريان (الخطوة ٢ — docs/PAYROLL_POLICY_INVENTORY.md).

المعادلات في الكود؛ **القيم والاختيارات** هنا. كل قيمة ليها تاريخ سريان، ونطاق:

| الأولوية | النطاق | `scope` |
|---|---|---|
| ١ | استثناء معتمد خاص بالموظف | `employee` (scope_id = رقم الموظف) |
| ٢ | مجموعة / فرع (لو مفعّلة) | `group` (scope_id = اسم المجموعة، من `employees.branch_location`) |
| ٣ | سياسة الشركة | `company` |
| ٤ | الإعداد القديم في صفحة الإعدادات (`salary_settings_v2`) — ساري «من البداية» | انتقالي |
| ٥ | الافتراضي في الكود (`REGISTRY`) | `system` |

يعني من غير ولا سطر هنا كل حاجة زي ما هي بالظبط (٤ و٥). وأول ما الشركة تسجّل قيمة بتاريخ،
الأيام من التاريخ ده بتاخدها، واللي قبله على القديم.

## القواعد
- **السجل مابيتعدلش:** القيمة الجديدة سطر جديد. «الإلغاء» = `revoked_at` مع السبب (السطر يفضل).
- **يوم بيوم:** `resolve(key, employee, day)` — المحرك بيسأل عن كل يوم بقيمته (التأخير، السماح، …).
- **نسخة مع الكشف المعتمد:** `snapshot()` بيتحفظ في `payroll_runs.policy_snapshot` وقت الاعتماد.
- **أثر رجعي:** `impact()` بيطلع الأشهر المفتوحة اللي محتاجة إعادة حساب، والمقفولة اللي مش هتتغيّر.
- **القيم القانونية** (`legal=True`) بتتعرض «افتراضي — يحتاج مراجعة واعتماد».
"""
import json
from datetime import date, datetime

from flask_babel import lazy_gettext
from utils.i18n import t as gettext

BASE_DATE = '0001-01-01'
SCOPES = ('employee', 'group', 'leave_kind', 'item', 'company')
# أنواع الإجازة (leave_types.law_kind) — كل نوع ليه سياساته (نطاق leave_kind).
LEAVE_KINDS = [('annual', lazy_gettext('leave.annual')), ('sick', lazy_gettext('leave.sick')), ('emergency', lazy_gettext('leave.emergency')), ('unpaid', lazy_gettext('gC.pol_lk_unpaid')),
               ('hajj', lazy_gettext('gC.pol_lk_hajj')), ('maternity', lazy_gettext('gC.pol_lk_maternity')), ('bereavement', lazy_gettext('x.eos_death')), ('iddah', lazy_gettext('gC.pol_lk_iddah')),
               ('comp_rest', lazy_gettext('gC.pol_lk_comp_rest')), ('other', lazy_gettext('doc_type.other'))]

SECTIONS = [
    ('wage', lazy_gettext('gC.pol_sec_wage')),
    ('attendance', lazy_gettext('gC.pol_sec_attendance')),
    ('late', lazy_gettext('gC.pol_sec_late')),
    ('overtime', lazy_gettext('x.mp_ot')),
    ('leave', lazy_gettext('nav.leaves')),
    ('deductions', lazy_gettext('gC.pol_sec_deductions')),
    ('insurance', lazy_gettext('gC.pol_sec_insurance')),
    ('accounting', lazy_gettext('gC.pol_sec_accounting')),
]

_UNEXEC = [('pending_review', lazy_gettext('gC.pol_unexec_pending_review')), ('court_review', lazy_gettext('gC.pol_unexec_court_review')),
           ('review_only', lazy_gettext('gC.pol_unexec_review_only')), ('not_executed', lazy_gettext('gC.pol_unexec_not_executed'))]
_ITEM_IN = [('follow', lazy_gettext('gC.pol_itemin_follow')), ('1', lazy_gettext('gC.pol_itemin_1')), ('0', lazy_gettext('gC.pol_itemin_0'))]
ITEM_CALCS = ('absence', 'late', 'overtime', 'pifss', 'loan_cap')

# key: (القسم، الاسم، النوع، الاختيارات، الافتراضي في الكود، قانوني؟، يوم بيوم؟)
# «يوم بيوم» = المحرك بيقراها لكل يوم (فتغييرها في نص الشهر بيتطبق من يومه).
_R = [
    # --- الأجر
    ('daily_rate_basis', 'wage', lazy_gettext('gC.pol_r_daily_rate_basis'), 'choice',
     [('26', lazy_gettext('gC.pol_c_daily_rate_basis_26')), ('30', lazy_gettext('gC.pol_c_daily_rate_basis_30')), ('working', lazy_gettext('gC.pol_c_daily_rate_basis_working')), ('custom', lazy_gettext('gC.pol_c_daily_rate_basis_custom'))], '26', False, False),
    ('proration_basis', 'wage', lazy_gettext('gC.pol_r_proration_basis'), 'choice',
     [('daily_rate', lazy_gettext('gC.pol_c_proration_basis_daily_rate')), ('calendar', lazy_gettext('gC.pol_c_proration_basis_calendar')),
      ('schedule', lazy_gettext('gC.pol_c_proration_basis_schedule'))], 'daily_rate', True, False),
    ('daily_rate_custom_divisor', 'wage', lazy_gettext('gC.pol_r_daily_rate_custom_divisor'), 'number', None, '26', False, False),
    ('hourly_rate_basis', 'wage', lazy_gettext('gC.pol_r_hourly_rate_basis'), 'choice',
     [('shift', lazy_gettext('gC.pol_c_hourly_rate_basis_shift')), ('fixed', lazy_gettext('gC.pol_c_hourly_rate_basis_fixed'))], 'shift', False, False),
    ('hourly_rate_fixed_hours', 'wage', lazy_gettext('gC.pol_r_hourly_rate_fixed_hours'), 'number', None, '8', False, False),
    ('salary_day_basis', 'wage', lazy_gettext('gC.pol_r_salary_day_basis'), 'choice',
     [('period_average', lazy_gettext('gC.pol_c_salary_day_basis_period_average')), ('day', lazy_gettext('gC.pol_c_salary_day_basis_day'))], 'period_average', False, False),
    # الافتراضي موحّد على الأجر الشامل زي الغياب (2.45.91): قبل كده التأخير والإضافي والجزاءات كانوا على الأساسي بس.
    ('late_wage_base', 'wage', lazy_gettext('gC.pol_r_late_wage_base'), 'choice',
     [('wage', lazy_gettext('gC.pol_c_late_wage_base_wage')), ('basic', lazy_gettext('gC.pol_c_late_wage_base_basic'))], 'wage', True, False),
    ('overtime_wage_base', 'wage', lazy_gettext('gC.pol_r_overtime_wage_base'), 'choice',
     [('wage', lazy_gettext('gC.pol_c_late_wage_base_wage')), ('basic', lazy_gettext('gC.pol_c_late_wage_base_basic')),
      ('saudi_107', lazy_gettext('gC.pol_c_overtime_wage_base_saudi_107'))], 'wage', True, False),
    ('penalty_wage_base', 'wage', lazy_gettext('gC.pol_r_penalty_wage_base'), 'choice',
     [('wage', lazy_gettext('gC.pol_c_late_wage_base_wage')), ('basic', lazy_gettext('gC.pol_c_late_wage_base_basic'))], 'wage', True, False),
    ('loan_cap_wage_base', 'wage', lazy_gettext('gC.pol_r_loan_cap_wage_base'), 'choice',
     [('wage', lazy_gettext('gC.pol_c_late_wage_base_wage')), ('basic', lazy_gettext('gC.pol_c_late_wage_base_basic'))], 'wage', False, False),
    ('pifss_wage_base', 'wage', lazy_gettext('gC.pol_r_pifss_wage_base'), 'choice',
     [('wage', lazy_gettext('gC.pol_c_late_wage_base_wage')), ('basic', lazy_gettext('gC.pol_c_late_wage_base_basic'))], 'wage', True, False),
    ('absence_deduction_base', 'wage', lazy_gettext('gC.pol_r_absence_deduction_base'), 'choice',
     [('wage', lazy_gettext('gC.pol_c_late_wage_base_wage')), ('basic', lazy_gettext('gC.pol_c_late_wage_base_basic'))], 'wage', False, False),
    ('rounding_display_decimals', 'wage', lazy_gettext('gC.pol_r_rounding_display_decimals'), 'number', None, '2', False, False),
    # --- الحضور
    ('default_hours_per_day', 'attendance', lazy_gettext('gC.pol_r_default_hours_per_day'), 'number', None, '8', False, False),
    ('default_weekly_off', 'attendance', lazy_gettext('gC.pol_r_default_weekly_off'), 'choice',
     [('5,6', lazy_gettext('days.fri_sat')), ('5', lazy_gettext('x.fri_only')), ('6,0', lazy_gettext('days.sat_sun')), ('0', lazy_gettext('gC.pol_c_default_weekly_off_0')), ('4,5', lazy_gettext('gC.pol_c_default_weekly_off_4_5'))],
     '5,6', False, False),
    ('missing_punch_policy', 'attendance', lazy_gettext('header.missing_punch_policy'), 'choice',
     [('invalid', lazy_gettext('gC.pol_c_missing_punch_policy_invalid')), ('penalty_tiered', lazy_gettext('gC.pol_c_missing_punch_policy_penalty_tiered'))], 'penalty_tiered', False, False),
    ('missing_punch_penalty_1', 'attendance', lazy_gettext('gC.pol_r_missing_punch_penalty_1'), 'number', None, '0', False, False),
    ('missing_punch_penalty_2', 'attendance', lazy_gettext('gC.pol_r_missing_punch_penalty_2'), 'number', None, '0.25', False, False),
    ('missing_punch_penalty_3', 'attendance', lazy_gettext('gC.pol_r_missing_punch_penalty_3'), 'number', None, '1.0', False, False),
    # تطبيع البصمات (utils/workday): المكرّر يتشال للحساب بس، والسجلّ الخام زي ما هو.
    ('punch_duplicate_window_minutes', 'attendance', lazy_gettext('gC.pol_r_punch_duplicate_window_minutes'), 'number', None, '3', False, True),
    ('punch_short_pair_minutes', 'attendance', lazy_gettext('gC.pol_r_punch_short_pair_minutes'), 'number', None, '30', False, True),
    ('punch_short_pair_action', 'attendance', lazy_gettext('gC.pol_r_punch_short_pair_action'), 'choice',
     [('missing_punch', lazy_gettext('gC.pol_c_punch_short_pair_action_missing_punch')),
      ('as_recorded', lazy_gettext('gC.pol_c_punch_short_pair_action_as_recorded'))], 'missing_punch', False, True),
    # الشفت المرن «ساعات ثابتة»: النقص عن ساعات اليوم. «يومي» = انصراف بنفس سماح وسياسة الانصراف؛
    # «لا» = السلوك القديم (مابيتحسبش). القواعد اللي كانت موجودة قبل v69 اتثبّتت على «لا».
    ('flex_shortfall_mode', 'attendance', lazy_gettext('gC.pol_r_flex_shortfall_mode'), 'choice',
     [('daily', lazy_gettext('gC.pol_c_flex_shortfall_mode_daily')), ('none', lazy_gettext('gC.pol_c_flex_shortfall_mode_none'))],
     'daily', False, True),
    ('presence_missing_policy', 'attendance', lazy_gettext('gC.pol_r_presence_missing_policy'), 'choice',
     [('warning', lazy_gettext('gC.pol_c_presence_missing_policy_warning')), ('deduct_fraction', lazy_gettext('gC.pol_c_presence_missing_policy_deduct_fraction')), ('penalty_tiered', lazy_gettext('gC.pol_c_presence_missing_policy_penalty_tiered'))], 'warning', False, False),
    ('presence_penalty_day_fraction', 'attendance', lazy_gettext('gC.pol_r_presence_penalty_day_fraction'), 'number', None, '0.25', False, False),
    ('presence_penalty_1', 'attendance', lazy_gettext('gC.pol_r_presence_penalty_1'), 'number', None, '0', False, False),
    ('presence_penalty_2', 'attendance', lazy_gettext('gC.pol_r_presence_penalty_2'), 'number', None, '0.25', False, False),
    ('presence_penalty_3', 'attendance', lazy_gettext('gC.pol_r_presence_penalty_3'), 'number', None, '0.5', False, False),
    ('presence_penalty_monthly_cap_days', 'attendance', lazy_gettext('gC.pol_r_presence_penalty_monthly_cap_days'), 'number', None, '5', False, False),
    # --- التأخير (يوم بيوم)
    ('grace_late_minutes', 'late', lazy_gettext('gC.pol_r_grace_late_minutes'), 'number', None, '10', False, True),
    ('late_arrival_policy', 'late', lazy_gettext('label.late_arrival_policy'), 'choice',
     [('actual_time', lazy_gettext('gC.pol_c_late_arrival_policy_actual_time')), ('quarter_day', lazy_gettext('x.late_policy_quarter_day')), ('half_day', lazy_gettext('x.half_day')),
      ('full_day', lazy_gettext('x.full_day')), ('warning', lazy_gettext('gC.pol_c_presence_missing_policy_warning'))], 'actual_time', False, True),
    ('grace_early_minutes', 'late', lazy_gettext('gC.pol_r_grace_early_minutes'), 'number', None, '5', False, True),
    ('early_departure_grace_minutes', 'late', lazy_gettext('gC.pol_r_early_departure_grace_minutes'), 'number', None, '5', False, True),
    ('early_departure_policy', 'late', lazy_gettext('header.early_departure_policy'), 'choice',
     [('actual_time', lazy_gettext('gC.pol_c_late_arrival_policy_actual_time')), ('quarter_day', lazy_gettext('x.late_policy_quarter_day')), ('half_day', lazy_gettext('x.half_day')),
      ('full_day', lazy_gettext('x.full_day')), ('warning', lazy_gettext('gC.pol_c_presence_missing_policy_warning'))], 'actual_time', False, True),
    ('late_count_from', 'late', lazy_gettext('gC.pol_r_late_count_from'), 'choice',
     [('shift_start', lazy_gettext('gC.pol_c_late_count_from_shift_start')), ('grace_end', lazy_gettext('gC.pol_c_late_count_from_grace_end'))], 'shift_start', False, True),
    ('early_count_from', 'late', lazy_gettext('gC.pol_r_early_count_from'), 'choice',
     [('shift_end', lazy_gettext('gC.pol_c_early_count_from_shift_end')), ('grace_end', lazy_gettext('gC.pol_c_late_count_from_grace_end'))], 'shift_end', False, True),
    ('hourly_perm_effect', 'late', lazy_gettext('gC.pol_r_hourly_perm_effect'), 'choice',
     [('cancel', lazy_gettext('gC.pol_c_hourly_perm_effect_cancel')), ('reduce', lazy_gettext('gC.pol_c_hourly_perm_effect_reduce'))], 'cancel', False, True),
    ('penalty_monthly_cap_days', 'late', lazy_gettext('gC.pol_r_penalty_monthly_cap_days'), 'number', None, '5', True, False),
    # --- الإضافي
    ('overtime_net_of_late', 'overtime', lazy_gettext('gC.pol_r_overtime_net_of_late'), 'choice',
     [('0', lazy_gettext('x.no')), ('1', lazy_gettext('x.yes'))], '0', False, True),
    ('overtime_round_to_minutes', 'overtime', lazy_gettext('gC.pol_r_overtime_round_to_minutes'), 'number', None, '0', False, True),
    ('overtime_review_minutes', 'overtime', lazy_gettext('gC.pol_r_overtime_review_minutes'), 'number', None, '15', True, True),
    ('overtime_min_minutes', 'overtime', lazy_gettext('gC.pol_r_overtime_min_minutes'), 'number', None, '0', False, True),
    ('overtime_requires_approval', 'overtime', lazy_gettext('gC.pol_r_overtime_requires_approval'), 'choice',
     [('0', lazy_gettext('gC.pol_c_overtime_requires_approval_0')), ('1', lazy_gettext('gC.pol_c_overtime_requires_approval_1'))], '0', False, True),
    ('overtime_cap_action', 'overtime', lazy_gettext('gC.pol_r_overtime_cap_action'), 'choice',
     [('warn', lazy_gettext('gC.pol_c_overtime_cap_action_warn')), ('block', lazy_gettext('gC.pol_c_overtime_cap_action_block'))], 'warn', False, False),
    ('comp_rest_policy', 'overtime', lazy_gettext('gC.pol_r_comp_rest_policy'), 'choice',
     [('none', lazy_gettext('gC.pol_c_comp_rest_policy_none')), ('track', lazy_gettext('gC.pol_c_comp_rest_policy_track'))], 'none', True, False),
    ('comp_rest_min_hours', 'overtime', lazy_gettext('gC.pol_r_comp_rest_min_hours'), 'number', None, '4', True, False),
    # رمضان (المادة 64): الشغل بعد حدّ الـ6 ساعات بيتسجّل دايمًا؛ «تنبيه» = قرار HR (الافتراضي، زي ما كان)،
    # «ادفع» = إضافي من حدّ رمضان.
    ('ramadan_overtime_mode', 'overtime', lazy_gettext('gC.pol_r_ramadan_overtime_mode'), 'choice',
     [('warn', lazy_gettext('gC.pol_c_ramadan_overtime_mode_warn')), ('pay', lazy_gettext('gC.pol_c_ramadan_overtime_mode_pay'))],
     'warn', True, True),
    ('weekday_ot_multiplier', 'overtime', lazy_gettext('gC.pol_r_weekday_ot_multiplier'), 'number', None, '1.25', True, False),
    ('weekend_ot_multiplier', 'overtime', lazy_gettext('gC.pol_r_weekend_ot_multiplier'), 'number', None, '1.5', True, False),
    ('holiday_ot_multiplier', 'overtime', lazy_gettext('gC.pol_r_holiday_ot_multiplier'), 'number', None, '2.0', True, False),
    ('overtime_cap_monthly_hours', 'overtime', lazy_gettext('gC.pol_r_overtime_cap_monthly_hours'), 'number', None, '60', True, False),
    # --- الإجازات (الافتراضي لكل الأنواع — وكل نوع يقدر ياخد قيمته بنطاق «نوع إجازة»)
    ('leave_day_basis', 'leave', lazy_gettext('gC.pol_r_leave_day_basis'), 'choice',
     [('working', lazy_gettext('gC.pol_c_leave_day_basis_working')), ('calendar', lazy_gettext('gC.pol_c_leave_day_basis_calendar'))], 'working', False, True),
    ('leave_excludes_rest', 'leave', lazy_gettext('gC.pol_r_leave_excludes_rest'), 'choice',
     [('1', lazy_gettext('gC.pol_c_leave_excludes_rest_1')), ('0', lazy_gettext('gC.pol_c_leave_excludes_rest_0'))], '1', False, True),
    ('leave_excludes_holidays', 'leave', lazy_gettext('gC.pol_r_leave_excludes_holidays'), 'choice',
     [('1', lazy_gettext('gC.pol_c_leave_excludes_holidays_1')), ('0', lazy_gettext('gC.pol_c_leave_excludes_rest_0'))], '1', False, True),
    ('leave_punch_policy', 'leave', lazy_gettext('gC.pol_r_leave_punch_policy'), 'choice',
     [('keep_leave', lazy_gettext('gC.pol_c_leave_punch_policy_keep_leave')), ('count_as_work', lazy_gettext('gC.pol_c_leave_punch_policy_count_as_work'))],
     'keep_leave', False, True),
    ('sick_chronic_case', 'leave', lazy_gettext('gC.pol_r_sick_chronic_case'), 'choice',
     [('none', lazy_gettext('gC.pol_c_sick_chronic_case_none')),
      ('no_deduction', lazy_gettext('gC.pol_c_sick_chronic_case_no_deduction'))], 'none', True, False),
    ('sick_tier_count_basis', 'leave', lazy_gettext('gC.pol_r_sick_tier_count_basis'), 'choice',
     [('working', lazy_gettext('gC.pol_c_sick_tier_count_basis_working')), ('calendar', lazy_gettext('gC.pol_c_sick_tier_count_basis_calendar'))], 'working', True, False),
    ('sick_tier_year_basis', 'leave', lazy_gettext('gC.pol_r_sick_tier_year_basis'), 'choice',
     [('calendar', lazy_gettext('gC.pol_c_sick_tier_year_basis_calendar')), ('hire', lazy_gettext('gC.pol_c_sick_tier_year_basis_hire'))], 'calendar', True, False),
    ('leave_earned_per_month', 'leave', lazy_gettext('gC.pol_r_leave_earned_per_month'), 'number', None, '2.5', True, False),
    ('leave_migration_cutoff_date', 'leave', lazy_gettext('gC.pol_r_leave_migration_cutoff_date'), 'date', None, '', False, False),
    ('hourly_perm_max_hours_per_day', 'leave', lazy_gettext('gC.pol_r_hourly_perm_max_hours_per_day'), 'number', None, '2', False, False),
    ('hourly_perm_max_days_per_month', 'leave', lazy_gettext('gC.pol_r_hourly_perm_max_days_per_month'), 'number', None, '4', False, False),
    # --- الخصومات
    ('net_floor_order', 'deductions', lazy_gettext('gC.pol_r_net_floor_order'), 'choice',
     [('loans_tx_penalties', lazy_gettext('gC.pol_c_net_floor_order_loans_tx_penalties')), ('penalties_tx_loans', lazy_gettext('gC.pol_c_net_floor_order_penalties_tx_loans')),
      ('tx_loans_penalties', lazy_gettext('gC.pol_c_net_floor_order_tx_loans_penalties'))], 'loans_tx_penalties', False, False),
    ('unexecuted_overpayment_recovery', 'deductions', lazy_gettext('gC.pol_r_unexecuted_overpayment_recovery'), 'choice', _UNEXEC, 'pending_review', False, False),
    ('unexecuted_court_garnishment', 'deductions', lazy_gettext('gC.pol_r_unexecuted_court_garnishment'), 'choice', _UNEXEC, 'court_review', True, False),
    ('unexecuted_admin_penalty', 'deductions', lazy_gettext('gC.pol_r_unexecuted_admin_penalty'), 'choice', _UNEXEC, 'review_only', False, False),
    ('unexecuted_attendance', 'deductions', lazy_gettext('gC.pol_r_unexecuted_attendance'), 'choice', _UNEXEC, 'not_executed', False, False),
    ('unexecuted_other', 'deductions', lazy_gettext('gC.pol_r_unexecuted_other'), 'choice', _UNEXEC, 'pending_review', False, False),
    # البدلات بند بند (نطاق «بند» = كود البند): تتبع سياسة الحساب، أو تدخل، أو ماتدخلش.
    ('item_in_absence', 'deductions', lazy_gettext('gC.pol_r_item_in_absence'), 'choice', _ITEM_IN, 'follow', False, False),
    ('item_in_late', 'deductions', lazy_gettext('gC.pol_r_item_in_late'), 'choice', _ITEM_IN, 'follow', False, False),
    ('item_in_overtime', 'deductions', lazy_gettext('gC.pol_r_item_in_overtime'), 'choice', _ITEM_IN, 'follow', False, False),
    ('item_in_pifss', 'deductions', lazy_gettext('gC.pol_r_item_in_pifss'), 'choice', _ITEM_IN, 'follow', True, False),
    ('item_in_loan_cap', 'deductions', lazy_gettext('gC.pol_r_item_in_loan_cap'), 'choice', _ITEM_IN, 'follow', False, False),
    ('admin_penalty_in_cap', 'deductions', lazy_gettext('gC.pol_r_admin_penalty_in_cap'), 'choice',
     [('1', lazy_gettext('gC.pol_c_admin_penalty_in_cap_1')), ('0', lazy_gettext('gC.pol_c_admin_penalty_in_cap_0'))], '1', True, False),
    ('payslip_publish', 'deductions', lazy_gettext('gC.pol_r_payslip_publish'), 'choice',
     [('on_lock', lazy_gettext('gC.pol_c_payslip_publish_on_lock')), ('manual', lazy_gettext('gC.pol_c_payslip_publish_manual'))], 'on_lock', False, False),
    ('unlock_reason_min_chars', 'deductions', lazy_gettext('gC.pol_r_unlock_reason_min_chars'), 'number', None, '10', False, False),
    ('debt_cap_includes_overpayment', 'deductions', lazy_gettext('gC.pol_r_debt_cap_includes_overpayment'), 'choice',
     [('1', lazy_gettext('gC.pol_c_debt_cap_includes_overpayment_1')), ('0', lazy_gettext('gC.pol_c_debt_cap_includes_overpayment_0'))], '1', True, False),
    ('loan_deduction_cap_pct', 'deductions', lazy_gettext('gC.pol_r_loan_deduction_cap_pct'), 'number', None, '10', True, False),
    # --- التأمينات
    ('gl_salaries_expense', 'accounting', lazy_gettext('gC.pol_r_gl_salaries_expense'), 'text', None, 'مصروف الرواتب والأجور', False, False),
    ('gl_pifss_expense', 'accounting', lazy_gettext('gC.pol_r_gl_pifss_expense'), 'text', None, 'مصروف التأمينات الاجتماعية', False, False),
    ('gl_salaries_payable', 'accounting', lazy_gettext('gC.pol_r_gl_salaries_payable'), 'text', None, 'رواتب مستحقة الدفع', False, False),
    ('gl_pifss_payable', 'accounting', lazy_gettext('gC.pol_r_gl_pifss_payable'), 'text', None, 'التأمينات الاجتماعية المستحقة', False, False),
    ('gl_employee_loans', 'accounting', lazy_gettext('gC.pol_r_gl_employee_loans'), 'text', None, 'سلف الموظفين', False, False),
    ('gl_penalties_income', 'accounting', lazy_gettext('gC.pol_r_gl_penalties_income'), 'text', None, 'صندوق حصيلة الجزاءات', True, False),
    ('gl_employee_receivables', 'accounting', lazy_gettext('gC.pol_r_gl_employee_receivables'), 'text', None, 'ذمم موظفين', False, False),
    ('gl_other_deductions', 'accounting', lazy_gettext('gC.pol_r_gl_other_deductions'), 'text', None, 'خصومات موظفين أخرى', False, False),
    ('pifss_enabled', 'insurance', lazy_gettext('gC.pol_r_pifss_enabled'), 'choice', [('0', lazy_gettext('gC.pol_c_pifss_enabled_0')), ('1', lazy_gettext('gC.pol_c_pifss_enabled_1'))], '0', True, False),
    ('pifss_subject', 'insurance', lazy_gettext('gC.pol_r_pifss_subject'), 'choice',
     [('kuwaiti', lazy_gettext('gC.pol_c_pifss_subject_kuwaiti')), ('kuwaiti_gcc', lazy_gettext('gC.pol_c_pifss_subject_kuwaiti_gcc')),
      ('all', lazy_gettext('gC.pol_c_pifss_subject_all'))], 'kuwaiti', True, False),
    ('pifss_zero_earned', 'insurance', lazy_gettext('gC.pol_r_pifss_zero_earned'), 'choice',
     [('charge', lazy_gettext('gC.pol_c_pifss_zero_earned_charge')), ('skip', lazy_gettext('gC.pol_c_pifss_zero_earned_skip'))], 'charge', True, False),
    ('pifss_employee_pct', 'insurance', lazy_gettext('gC.pol_r_pifss_employee_pct'), 'number', None, '10.5', True, False),
    ('pifss_employer_pct', 'insurance', lazy_gettext('gC.pol_r_pifss_employer_pct'), 'number', None, '11.5', True, False),
    ('pifss_salary_cap', 'insurance', lazy_gettext('gC.pol_r_pifss_salary_cap'), 'number', None, '2750', True, False),
]
REGISTRY = {k: {'key': k, 'section': sec, 'label': lab, 'type': typ, 'choices': ch, 'default': d,
                'legal': legal, 'per_day': per_day}
            for k, sec, lab, typ, ch, d, legal, per_day in _R}
PER_DAY_KEYS = tuple(k for k, v in REGISTRY.items() if v['per_day'])


# ------------------------------------------------------------ المخطّط

def ensure_schema(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS payroll_policies (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        key TEXT NOT NULL,
        value TEXT NOT NULL,
        scope TEXT NOT NULL DEFAULT 'company',
        scope_id TEXT,
        effective_from TEXT NOT NULL,
        note TEXT,
        created_by INTEGER,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        revoked_by INTEGER,
        revoked_at DATETIME,
        revoke_reason TEXT)''')
    # موافقات الإضافي على اليوم (سياسة «الإضافي محتاج موافقة؟»).
    conn.execute('''CREATE TABLE IF NOT EXISTS overtime_approvals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_id INTEGER NOT NULL,
        work_date TEXT NOT NULL,
        minutes INTEGER NOT NULL,
        note TEXT,
        approved_by INTEGER,
        approved_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(employee_id, work_date))''')
    # صناديق التأمينات (لو فيه صناديق سارية، كل صندوق سطر لوحده بنسبه وسقفه؛ من غيرها: النسبة الواحدة القديمة).
    conn.execute('''CREATE TABLE IF NOT EXISTS pifss_funds (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        employee_pct REAL NOT NULL DEFAULT 0,
        employer_pct REAL NOT NULL DEFAULT 0,
        salary_cap REAL,
        country TEXT NOT NULL DEFAULT 'KW',
        effective_from TEXT NOT NULL,
        effective_to TEXT,
        note TEXT,
        created_by INTEGER,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP)''')
    try:                                     # قواعد قديمة قبل خانة الدولة
        conn.execute("ALTER TABLE pifss_funds ADD COLUMN country TEXT NOT NULL DEFAULT 'KW'")
    except Exception:
        pass
    conn.execute('CREATE INDEX IF NOT EXISTS ix_policies_key ON payroll_policies (key, scope, effective_from)')


# ------------------------------------------------------------ القراءة

class Policies:
    """كل السياسات محمّلة مرة واحدة للحساب (الكشف بيسأل آلاف المرات)."""

    def __init__(self, conn, legacy=None):
        ensure_schema(conn)
        if legacy is None:
            from utils.settings_utils import get_salary_settings_v2
            legacy = get_salary_settings_v2(conn, with_policies=False) or {}
        self.legacy = dict(legacy)
        self.rows = {}
        for r in conn.execute('''SELECT key, value, scope, scope_id, effective_from, id FROM payroll_policies
                                 WHERE revoked_at IS NULL ORDER BY effective_from, id''').fetchall():
            self.rows.setdefault(r['key'], []).append(dict(r))
        self._groups = {}

    def has_rows(self):
        return bool(self.rows)

    def base(self, key):
        """القيمة من غير أي سطر بتاريخ: القديم في الإعدادات، وإلا الافتراضي."""
        if key in self.legacy and self.legacy[key] not in (None, ''):
            return str(self.legacy[key]), 'legacy'
        return (REGISTRY[key]['default'] if key in REGISTRY else None), 'system'

    def resolve(self, key, employee_id=None, day=None, group=None, leave_kind=None, item=None):
        """(القيمة، المصدر، السطر أو None) السارية يوم `day` للموظف (ولنوع الإجازة لو اتبعت)."""
        day = (day.isoformat() if isinstance(day, (date, datetime)) else str(day or date.today().isoformat()))[:10]
        rows = self.rows.get(key)
        if rows:
            for scope, sid in (('employee', str(employee_id) if employee_id is not None else None),
                               ('group', group), ('leave_kind', leave_kind), ('item', item), ('company', None)):
                if scope != 'company' and not sid:
                    continue
                hit = None
                for r in rows:
                    if r['scope'] == scope and (scope == 'company' or str(r['scope_id']) == sid) \
                            and r['effective_from'] <= day:
                        hit = r                      # مترتبين بالتاريخ: الأخير هو الساري
                if hit:
                    return hit['value'], scope, hit
        v, src = self.base(key)
        return v, src, None

    def get(self, key, employee_id=None, day=None, group=None, leave_kind=None, item=None):
        return self.resolve(key, employee_id, day, group, leave_kind, item)[0]

    def item_included(self, calc, code, base, employee_id=None, day=None):
        """البند الثابت ده يدخل في الحساب ده؟ (سياسة البند، وإلا سياسة الحساب: wage = يدخل)."""
        v = self.get('item_in_' + calc, employee_id, day, item=code) if 'item_in_' + calc in self.rows else 'follow'
        return v == '1' or (v == 'follow' and base == 'wage')

    def leave_rules(self, kind, employee_id=None, day=None, group=None):
        """قواعد نوع الإجازة في اليوم ده: (تقويمي؟، تستثني الراحة؟، تستثني العطلات؟، البصمة تلغي الإجازة؟)."""
        g = lambda k: self.get(k, employee_id, day, group, kind or 'other')
        return (g('leave_day_basis') == 'calendar', g('leave_excludes_rest') != '0',
                g('leave_excludes_holidays') != '0', g('leave_punch_policy') == 'count_as_work')

    def day_view(self, base_sal, employee_id, day, group=None):
        """`sal` لليوم ده: الإعدادات + أي سياسة سارية يومها (للمفاتيح اللي ليها سطور بس — سريع)."""
        if not self.rows:
            return base_sal
        out = None
        for k in self.rows:
            v, src, _ = self.resolve(k, employee_id, day, group)
            if src in ('employee', 'group', 'company'):
                if out is None:
                    out = dict(base_sal)
                out[k] = v
        return out if out is not None else base_sal

    def snapshot(self, start_iso, end_iso):
        """اللي اتبنى عليه الكشف: القيم الأساسية + كل سطر كان ساري في أي يوم من الدورة."""
        used = []
        for k, rows in self.rows.items():
            for r in rows:
                if r['effective_from'] <= end_iso:
                    used.append({'id': r['id'], 'key': k, 'value': r['value'], 'scope': r['scope'],
                                 'scope_id': r['scope_id'], 'effective_from': r['effective_from']})
        base = {k: self.base(k)[0] for k in REGISTRY}
        return {'period': [start_iso, end_iso], 'base': base, 'rows': used,
                'taken_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S')}


def load(conn, legacy=None):
    return Policies(conn, legacy)


# ------------------------------------------------------------ الكتابة

def validate(key, value):
    meta = REGISTRY.get(key)
    if not meta:
        raise ValueError(gettext('gC.pol_err_unknown'))
    v = str(value if value is not None else '').strip()
    if meta['type'] == 'date':
        if not v:
            return ''
        try:
            return datetime.strptime(v[:10], '%Y-%m-%d').date().isoformat()
        except ValueError:
            raise ValueError(gettext('gC.pol_err_date', label=meta['label']))
    if meta['type'] == 'text':
        if not v or len(v) > 120:
            raise ValueError(gettext('gC.pol_err_text', label=meta['label']))
        return v
    if meta['type'] == 'choice':
        if v not in {c for c, _ in meta['choices']}:
            raise ValueError(gettext('gC.pol_err_choice', label=meta['label']))
    else:
        try:
            n = float(v)
        except ValueError:
            raise ValueError(gettext('gC.pol_err_number', label=meta['label']))
        if n < 0:
            raise ValueError(gettext('gC.pol_err_negative', label=meta['label']))
        v = ('%g' % n)
    return v


def add(conn, key, value, effective_from, user_id, scope='company', scope_id=None, note=''):
    """سطر جديد (مابيعدّلش القديم). يُرجع رقمه."""
    ensure_schema(conn)
    v = validate(key, value)
    if scope not in SCOPES:
        raise ValueError(gettext('gC.pol_err_scope'))
    if scope != 'company' and not str(scope_id or '').strip():
        raise ValueError(gettext('gC.pol_err_scope_id'))
    try:
        eff = datetime.strptime(str(effective_from)[:10], '%Y-%m-%d').date().isoformat()
    except ValueError:
        raise ValueError(gettext('gC.pol_err_eff'))
    if len((note or '').strip()) < 3:
        raise ValueError(gettext('gC.pol_err_note'))
    cur = conn.execute('''INSERT INTO payroll_policies (key, value, scope, scope_id, effective_from, note, created_by)
                          VALUES (?, ?, ?, ?, ?, ?, ?)''',
                       (key, v, scope, str(scope_id).strip() if scope_id not in (None, '') else None, eff,
                        note.strip(), user_id))
    return cur.lastrowid


def revoke(conn, policy_id, user_id, reason):
    ensure_schema(conn)
    if len((reason or '').strip()) < 3:
        raise ValueError(gettext('gC.pol_err_revoke_reason'))
    n = conn.execute('''UPDATE payroll_policies SET revoked_by = ?, revoked_at = CURRENT_TIMESTAMP, revoke_reason = ?
                        WHERE id = ? AND revoked_at IS NULL''', (user_id, reason.strip(), int(policy_id))).rowcount
    if not n:
        raise ValueError(gettext('gC.pol_err_not_found'))


def history(conn, key=None):
    ensure_schema(conn)
    q = '''SELECT p.*, u.username AS created_by_name FROM payroll_policies p
           LEFT JOIN users u ON u.id = p.created_by'''
    args = []
    if key:
        q += ' WHERE p.key = ?'
        args.append(key)
    q += ' ORDER BY p.id DESC LIMIT 300'
    return [dict(r) for r in conn.execute(q, args).fetchall()]


def impact(conn, effective_from):
    """تعديل ساري من تاريخ: الأشهر من الشهر ده لحد النهارده — المفتوحة (محتاجة إعادة حساب واعتماد)
    والمقفولة (مش هتتغيّر — نسختها محفوظة)."""
    from utils.payroll_engine import resolve_period
    try:
        d = datetime.strptime(str(effective_from)[:10], '%Y-%m-%d').date()
    except ValueError:
        return {'open': [], 'locked': []}
    today = date.today()
    m, y = d.month, d.year
    out = {'open': [], 'locked': []}
    for _ in range(36):
        ps, pe = resolve_period(conn, m, y)
        if ps > today:
            break
        if pe >= d:
            r = conn.execute('SELECT status FROM payroll_runs WHERE month = ? AND year = ?', (m, y)).fetchone()
            (out['locked'] if r and r['status'] == 'approved' else out['open']).append(
                {'month': m, 'year': y, 'saved': bool(r)})
        m, y = (1, y + 1) if m == 12 else (m + 1, y)
    return out


def snapshot_json(conn, start_iso, end_iso):
    return json.dumps(load(conn).snapshot(start_iso, end_iso), ensure_ascii=False)


# ------------------------------------------------------------ أيام الراحة بتاريخ سريان

def ensure_weekly_off_schema(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS employee_weekly_off_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_id INTEGER NOT NULL,
        days TEXT NOT NULL,
        effective_from TEXT NOT NULL,
        note TEXT,
        created_by INTEGER,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP)''')
    conn.execute('CREATE INDEX IF NOT EXISTS ix_weekly_off_emp ON employee_weekly_off_history (employee_id, effective_from)')


def record_weekly_off(conn, employee_id, days, effective_from, user_id=None, note=''):
    """أيام راحة الموظف من تاريخ (أرقام البرنامج: 0=الأحد … 6=السبت، مفصولة بفاصلة)."""
    ensure_weekly_off_schema(conn)
    vals = sorted({int(x) % 7 for x in str(days).split(',') if str(x).strip().isdigit()})
    eff = datetime.strptime(str(effective_from)[:10], '%Y-%m-%d').date().isoformat()
    conn.execute('DELETE FROM employee_weekly_off_history WHERE employee_id = ? AND effective_from = ?',
                 (int(employee_id), eff))
    conn.execute('INSERT INTO employee_weekly_off_history (employee_id, days, effective_from, note, created_by) '
                 'VALUES (?, ?, ?, ?, ?)', (int(employee_id), ','.join(map(str, vals)), eff, note or None, user_id))


def weekly_off_history(conn):
    ensure_weekly_off_schema(conn)
    out = {}
    for r in conn.execute('SELECT employee_id, days, effective_from FROM employee_weekly_off_history '
                          'ORDER BY employee_id, effective_from, id').fetchall():
        out.setdefault(r['employee_id'], []).append(
            (r['effective_from'], {int(x) for x in str(r['days']).split(',') if x.strip().isdigit()}))
    return out


# ------------------------------------------------------------ موافقات الإضافي

def approve_overtime(conn, employee_id, work_date, minutes, user_id, note=''):
    """موافقة على إضافي يوم (بالدقايق). صفر = مرفوض. موافقة تانية لنفس اليوم بتستبدل الأولى."""
    ensure_schema(conn)
    d = datetime.strptime(str(work_date)[:10], '%Y-%m-%d').date().isoformat()
    mins = max(0, int(round(float(minutes or 0))))
    conn.execute('DELETE FROM overtime_approvals WHERE employee_id = ? AND work_date = ?', (int(employee_id), d))
    conn.execute('INSERT INTO overtime_approvals (employee_id, work_date, minutes, note, approved_by) VALUES (?, ?, ?, ?, ?)',
                 (int(employee_id), d, mins, note or None, user_id))


def approved_overtime(conn, start_iso, end_iso):
    """{(موظف، يوم): دقايق} — من شاشة الموافقات، ومن طلبات الأوفرتايم المعتمدة لو موجودة."""
    ensure_schema(conn)
    out = {}
    for r in conn.execute('SELECT employee_id, work_date, minutes FROM overtime_approvals WHERE work_date BETWEEN ? AND ?',
                          (start_iso, end_iso)).fetchall():
        out[(int(r['employee_id']), r['work_date'])] = int(r['minutes'])
    try:
        for r in conn.execute("SELECT employee_id, payload FROM hr_requests WHERE type = 'overtime' AND status = 'approved'"):
            p = json.loads(r['payload'] or '{}')
            d = str(p.get('work_date') or '')[:10]
            if start_iso <= d <= end_iso and (int(r['employee_id']), d) not in out:
                out[(int(r['employee_id']), d)] = int(round(float(p.get('hours') or 0) * 60))
    except Exception:
        pass
    return out


# ------------------------------------------------------------ الراحة البديلة

def comp_rest_balance(conn, year=None, employee_id=None, min_hours=None):
    """رصيد الراحة البديلة من الأشهر المعتمدة: يوم عن كل يوم راحة/عطلة اشتغل فيه ≥ الحد،
    ناقص إجازات «راحة بديلة» المعتمدة. يُرجع [{employee_id, earned, taken, balance, days: [...]}]."""
    if min_hours is None:
        try:
            min_hours = float(load(conn).get('comp_rest_min_hours') or 4)
        except (TypeError, ValueError):
            min_hours = 4.0
    year = int(year or date.today().year)
    q = '''SELECT d.employee_id, d.day, d.kind, d.actual_hours FROM payroll_run_days d
             JOIN payroll_runs r ON r.id = d.run_id
             WHERE r.status = 'approved' AND d.kind IN ('rest', 'holiday') AND d.actual_hours >= ?
               AND substr(d.day, 1, 4) = ?'''
    args = [min_hours, str(year)]
    if employee_id:
        q += ' AND d.employee_id = ?'
        args.append(int(employee_id))
    out = {}
    for r in conn.execute(q, args).fetchall():
        e = out.setdefault(r['employee_id'], {'employee_id': r['employee_id'], 'earned': 0, 'taken': 0.0, 'days': []})
        e['earned'] += 1
        e['days'].append({'day': r['day'], 'kind': r['kind'], 'hours': r['actual_hours']})
    try:
        for r in conn.execute('''SELECT lr.employee_id, COALESCE(SUM(lr.days_count), 0) AS n FROM leave_requests lr
                                 JOIN leave_types lt ON lt.id = lr.leave_type_id
                                 WHERE lr.status = 'approved' AND COALESCE(lr.is_deleted, 0) = 0 AND lt.law_kind = 'comp_rest'
                                   AND substr(lr.start_date, 1, 4) = ? GROUP BY lr.employee_id''', (str(year),)):
            if employee_id and int(r['employee_id']) != int(employee_id):
                continue
            e = out.setdefault(r['employee_id'], {'employee_id': r['employee_id'], 'earned': 0, 'taken': 0.0, 'days': []})
            e['taken'] = float(r['n'] or 0)
    except Exception:
        pass
    for e in out.values():
        e['balance'] = e['earned'] - e['taken']
    return sorted(out.values(), key=lambda x: x['employee_id'])


# ------------------------------------------------------------ صناديق التأمينات

def pifss_funds(conn, day=None):
    """الصناديق السارية يوم `day` (كل صندوق: الاسم، نسبة الموظف والشركة، السقف). فاضية = النسبة القديمة."""
    ensure_schema(conn)
    d = (day.isoformat() if hasattr(day, 'isoformat') else str(day or date.today().isoformat()))[:10]
    return [dict(r) for r in conn.execute(
        '''SELECT * FROM pifss_funds WHERE effective_from <= ? AND (effective_to IS NULL OR effective_to >= ?)
           ORDER BY id''', (d, d)).fetchall()]


def add_pifss_fund(conn, name, employee_pct, employer_pct, salary_cap, effective_from, user_id, note='', country='KW'):
    ensure_schema(conn)
    from utils.labor_law import GCC_COUNTRIES
    country = (country or 'KW').upper()
    if country not in dict(GCC_COUNTRIES):
        raise ValueError(gettext('gC.pol_err_country'))
    if len((name or '').strip()) < 2:
        raise ValueError(gettext('gC.pol_err_fund_name'))
    try:
        e, r = float(employee_pct), float(employer_pct)
        cap = float(salary_cap) if str(salary_cap or '').strip() else None
        eff = datetime.strptime(str(effective_from)[:10], '%Y-%m-%d').date().isoformat()
    except ValueError:
        raise ValueError(gettext('gC.pol_err_fund_nums'))
    if not (0 <= e <= 100 and 0 <= r <= 100):
        raise ValueError(gettext('gC.pol_err_pct'))
    cur = conn.execute('''INSERT INTO pifss_funds (name, employee_pct, employer_pct, salary_cap, country, effective_from,
                          note, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                       (name.strip(), e, r, cap, country, eff, note or None, user_id))
    return cur.lastrowid


def end_pifss_fund(conn, fund_id, effective_to):
    """الصندوق بيقف من تاريخ (اليوم ده آخر يوم) — السطر مابيتمسحش."""
    ensure_schema(conn)
    to = datetime.strptime(str(effective_to)[:10], '%Y-%m-%d').date().isoformat()
    conn.execute('UPDATE pifss_funds SET effective_to = ? WHERE id = ?', (to, int(fund_id)))


def overlay_today(conn, sal):
    """القيم السارية النهارده على مستوى الشركة فوق الإعدادات — للشاشات اللي بتقرا الإعداد مرة واحدة
    (رصيد الإجازات، حدود الاستئذان…). محرك الرواتب مابيستخدمهاش: بيسأل عن كل يوم بقيمته."""
    try:
        P = Policies(conn, legacy=dict(sal))
    except Exception:
        return sal
    out = dict(sal)
    for k in P.rows:
        v, src, _ = P.resolve(k)
        if src == 'company':
            out[k] = v
    return out
