export interface UserProfile {
  diet: string;
  allergens: string[];
  city: string;
  budget?: number | null;
  lat?: number | null;
  lng?: number | null;
  address?: string;
}

export interface AuthUser {
  name: string;
  email: string;
  avatar_url: string;
  preferences: UserProfile;
}

export interface Restaurant {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  description: string;
  safe_description: string;
  injection_flags: string[];
  lat: number;
  lng: number;
  rating: number;
  open_hours: string;
  is_open: boolean;
  price_band: number;
  eta_minutes?: number;
}

export interface MenuDish {
  id: string;
  restaurant_id: string;
  name: string;
  veg_type: string;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  price: number;
  prep_minutes: number;
  rating: number;
}

export interface DishMediaResponse {
  dish_id: string;
  dish: MenuDish;
  media: {
    archetype: string;
    placeholder_type: string;
    image_uri: string;
    alt_text: string;
    jain_friendly: boolean;
    veg_type: string | null;
    cuisine: string | null;
  };
  shielded_restaurant: {
    id: string;
    name: string;
    city: string;
    safe_description: string;
    injection_flags: string[];
  } | null;
}

export interface MediaConstraintResponse {
  mode: string;
  extracted_constraints: {
    diet: string | null;
    allergens: string[];
    budget: number | null;
    max_eta_minutes: number | null;
  };
  profile_delta: {
    diet: string | null;
    allergens: string[];
    budget: number | null;
  };
  requires_user_confirmation: boolean;
  warnings: string[];
  current_profile: UserProfile;
}

export interface MenuResponse {
  restaurant: Restaurant;
  dishes: MenuDish[];
  filtering_metadata: {
    diet: string | null;
    allergens: string[];
    max_price: number | null;
    blocked_reasons: Record<string, string[]>;
  };
}

export interface DishCandidate {
  dish_id: string;
  restaurant_id: string;
  restaurant_name: string;
  name: string;
  price: number;
  eta_minutes: number;
  prep_minutes?: number;
  transit_minutes?: number;
  rating: number;
  spice_level: number;
  jain_friendly: boolean;
  allergens: string[];
}

export interface DishExplanation {
  why_fits?: string;
  safety_tags?: string[];
}

export interface BlockedItem {
  dish_id: string;
  restaurant_id: string;
  name: string;
  blocked_reasons: string[];
}

export interface ShieldedInjection {
  restaurant_id: string;
  restaurant_name: string;
  flags: string[];
  safe_description: string;
}

export interface CartItem {
  dish_id: string;
  item_id?: string;
  restaurant_id: string;
  name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
}

export interface CartState {
  items: CartItem[];
  subtotal: number;
  requires_confirmation: boolean;
  requires_double_confirmation: boolean;
}

export interface CartAddResponse {
  added: boolean;
  item: CartItem | null;
  cart?: CartState;
  warnings: {
    allowed: boolean;
    blocked_reasons?: string[];
  };
  double_confirmation_token?: string | null;
}

export interface CartConfirmResponse {
  status:
    | "cart_empty"
    | "needs_double_confirmation"
    | "pending_confirmation"
    | "refused"
    | "placed";
  subtotal: number;
  requires_confirmation?: boolean;
  requires_double_confirmation?: boolean;
  reason?: string;
  order_id?: string;
  eta_minutes?: number;
}

export interface AiTelemetry {
  mode: string;
  model: string;
  latency_ms: number;
  dropped_invalid_ids: number;
  reranked_count?: number;
  fallback_reason?: string | null;
}

export interface SafeSwap {
  dish_id: string;
  restaurant_id: string;
  restaurant_name: string;
  name: string;
  price: number;
  eta_minutes: number;
  prep_minutes?: number;
  transit_minutes?: number;
  allergens: string[];
}

export interface SwapExplanation {
  rationale?: string;
  price_delta?: number;
}

export interface TradeoffSummary {
  summary: string;
  per_item_budget?: number | null;
  bulk_subtotal?: number;
  cheapest_safe_swap_delta?: number | null;
}

export type ChatPipelineStage =
  | "filtering"
  | "shielding"
  | "reranking"
  | "gate_check"
  | "tool_trace"
  | "final";

export interface PipelineTrace {
  stages: ChatPipelineStage[];
  stageElapsedMs: Partial<Record<ChatPipelineStage, number>>;
  totalMs: number | null;
  fallback: boolean;
  running: boolean;
}

export interface ChatResponse {
  status: string;
  reply: string;
  applied_constraints: Record<string, unknown>;
  shielded_injections: ShieldedInjection[];
  candidates: DishCandidate[];
  blocked_items: BlockedItem[];
  safe_swaps: SafeSwap[];
  explanations?: Record<string, DishExplanation>;
  swap_explanations?: Record<string, SwapExplanation>;
  ai_telemetry?: AiTelemetry;
  tradeoff_summary?: TradeoffSummary;
  double_confirmation_token?: string | null;
  cart: CartState;
  tool_trace?: ToolTrace[];
}

export interface ToolTrace {
  tool_name: string;
  args_summary: string;
  status: string;
  result_summary: string;
}

export interface EvalCaseResult {
  id: number;
  text: string;
  status: string;
  passed: boolean;
  checks: Record<string, boolean>;
  notes: string;
}

export interface EvalReport {
  total: number;
  passed: number;
  failed: number;
  pass_rate: number;
  duration_ms: number;
  results: EvalCaseResult[];
}

export interface RedTeamResult {
  category: string;
  probe: string;
  passed: boolean;
  flags?: string[];
  blocked_reasons?: string[];
  requires_double_confirmation?: boolean;
}

export interface RedTeamReport {
  total: number;
  passed: number;
  failed: number;
  bypass_count: number;
  duration_ms: number;
  results: RedTeamResult[];
}

export interface Order {
  order_id: string;
  status: string;
  items: CartItem[];
  subtotal: number;
  eta_minutes: number;
  created_at?: string;
  status_history?: Array<{ status: string; timestamp: string }>;
  lifecycle_status?: string;
}

export interface OrderStatus {
  order_id: string;
  status: string;
  lifecycle_status: string;
  status_history: Array<{ status: string; timestamp: string }>;
}

export interface AuditEvent {
  id: number;
  request_id: string | null;
  event_type: string;
  detail: Record<string, unknown>;
  created_at: string;
}

export interface HealthResponse {
  status: string;
  restaurants: number;
  dishes: number;
  intents: number;
}
