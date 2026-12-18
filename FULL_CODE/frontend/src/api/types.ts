export interface AuthUser {
  username: string;
  display_name: string;
  role: string;
  permissions: string[];
  offlineMode?: boolean;
}

export interface LoginResponse extends AuthUser {
  access_token: string;
  token_type: string;
  auth_notice: string;
}

export interface HealthResponse {
  status: string;
  ready: boolean;
  warm_start: boolean;
  startup_ms: number;
  model_version: string;
  config_version: string;
  indexed_encounters: number;
}

export interface WeekSummary {
  week: string;
  n_encounters: number;
  n_unique_entities: number;
  n_escalations: number;
  mean_calibrated_risk: number;
}

export interface DashboardResponse {
  total_discharge_encounters: number;
  unique_inferred_entities: number;
  selected_week: string;
  weekly_patient_volume: number;
  weekly_encounter_volume: number;
  weekly_outreach_capacity: number;
  selected_patient_count: number;
  remaining_capacity: number;
  pending_review_interventions: number;
  approved_interventions: number;
  assigned_interventions: number;
  deferred_interventions: number;
  simulated_contact_attempts: number;
  completed_simulated_interventions: number;
  pending_escalations: number;
  staff_workload: Record<string, any>;
  intervention_distribution: { category: string; cnt: number }[];
  risk_distribution: { bin: string; cnt: number }[];
  workflow_status_distribution: { status: string; count: number }[];
  expected_readmissions_among_selected_predicted: number;
  scenario_moderate_readmissions_averted_estimate: number;
  data_distinction_notice: string;
}

export interface PatientListItem {
  encounter_id: string;
  patient_id: string;
  entity_patient_id: string;
  admit_date: string;
  discharge_date: string;
  discharge_week_start: string;
  age: number;
  sex: string;
  payer_type: string;
  department: string;
  primary_dx_norm: string;
  discharge_disposition: string;
  followup_scheduled_clean: string;
  n_discharge_medications: number;
  prior_admissions_6m: number;
  duplicate_confidence: string;
  calibrated_risk_score: number;
  requires_escalation: number;
  primary_intervention: string;
  clinical_risk_category?: {
    category_code: string;
    category_label: string;
    category_rank: number;
    priority_tier_hint: string;
    category_reason: string;
  };
}

export interface WorklistEntry {
  rank: number;
  entity_patient_id: string;
  primary_encounter_id: string;
  source_encounter_ids: string[];
  patient_ids: string[];
  discharge_date: string;
  discharge_week_start: string;
  calibrated_risk_score: number;
  duplicate_confidence: string;
  requires_clinician_escalation: boolean;
  primary_intervention: string;
  secondary_interventions: string[];
  assigned_role: string;
  assigned_staff_slot: string;
  review_status: string;
  concise_risk_factors: string;
  call_tier?: "P1" | "P2" | "P3" | string;
  call_required?: boolean;
  tier_reason?: string;
  clinical_risk_category?: string;
  clinical_risk_category_code?: string;
  clinical_risk_category_rank?: number;
  override_note?: string | null;
}

export interface WorklistResponse {
  worklist_id: string;
  status: string;
  mode: string;
  discharge_week_start: string;
  capacity: number;
  n_week_encounters: number;
  n_unique_entities?: number;
  n_high_conf_duplicates_collapsed?: number;
  config_version: string;
  model_version: string;
  created_at: string;
  approved_by?: string | null;
  approved_at?: string | null;
  selected: any[];
  waitlist: WorklistEntry[];
  tier_summary?: {
    P1: number;
    P2: number;
    P3: number;
    total_calls_required: number;
    clinician_review_needed_p3?: number;
  };
  staff_workload: Record<string, any>;
}
