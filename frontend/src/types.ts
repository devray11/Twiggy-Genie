export interface UserProfile {
  diet: string;
  allergens: string[];
  city: string;
  budget?: number | null;
  lat?: number | null;
  lng?: number | null;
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

export interface ChatResponse {
  status: string;
  reply: string;
  applied_constraints: Record<string, unknown>;
  shielded_injections: ShieldedInjection[];
  candidates: DishCandidate[];
  blocked_items: BlockedItem[];
  safe_swaps: Array<{
    dish_id: string;
    restaurant_id: string;
    restaurant_name: string;
    name: string;
    price: number;
    eta_minutes: number;
    prep_minutes?: number;
    transit_minutes?: number;
    allergens: string[];
  }>;
  cart: CartState;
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

export interface Order {
  order_id: string;
  status: string;
  items: CartItem[];
  subtotal: number;
  eta_minutes: number;
}

export interface HealthResponse {
  status: string;
  restaurants: number;
  dishes: number;
  intents: number;
}
