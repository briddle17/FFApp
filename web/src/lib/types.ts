// Types mirror the real JSON returned by the FastAPI backend (api/routers/*.py). Nullable fields are
// null in the payload (NaN/inf are converted server-side).

import type { InjuryInfo } from "./injury";

export interface Sport {
  id: string;
  name: string;
  icon: string;
  positions: string[];
  lineup_positions: string[];
  scoring_presets: string[];
  features: string[];
  first_season: number;
  position_colors: Record<string, string>;
  season: number;
  week: number;
  max_week: number;
}

export interface LeagueSetting {
  key: string;
  platform: "sleeper" | "espn" | string;
  league_id: string;
  name: string;
  sport: string;
  has_credentials: boolean;
}

export interface Settings {
  leagues: LeagueSetting[];
  default: string | null;
  sleeper_username: string | null;
}

export interface LeagueIn {
  platform: "sleeper" | "espn";
  league_id: string;
  name?: string;
  sport?: string;
  espn_s2?: string;
  swid?: string;
  team_id?: string;
}

export interface LeagueLookupItem {
  league_id: string;
  name: string;
  platform: string;
  saved: boolean;
}

// ----------------------------------------------------------------------------- players

export interface PlayerRow {
  player_id: string;
  name: string;
  position: string;
  team: string | null;
  opp: string | null;
  game_id: string | null;
  headshot: string | null;
  /** The projection used everywhere: our model blended 50/50 with this week's FantasyPros consensus when
   *  available (D/ST stays on our model). */
  proj: number;
  /** Our model's own projection (what the stat line adds up to). */
  model_proj?: number | null;
  /** FantasyPros consensus position rank this week (null = not ranked / week not blended). */
  expert_rank?: number | null;
  actual: number | null;
  p10: number;
  p50: number;
  p90: number;
  locked: boolean;
  injury: string;
  /** Football: the injury news block (null when the player has no report). Absent for basketball. */
  injury_info?: InjuryInfo | null;
  p_play: number | null;
  team_implied: number | null;
  game_total: number | null;
  low_data: boolean;
  pass_att: number | null;
  pass_cmp: number | null;
  pass_yds: number | null;
  pass_td: number | null;
  pass_int: number | null;
  rush_att: number | null;
  rush_yds: number | null;
  rush_td: number | null;
  targets: number | null;
  rec: number | null;
  rec_yds: number | null;
  rec_td: number | null;
  fg_made: number | null;
  pat_made: number | null;
  dst_sacks: number | null;
  dst_int: number | null;
  dst_fum_rec: number | null;
  points_allowed: number | null;
  tshare: number | null;
  cshare: number | null;
  qshare: number | null;
  /** Basketball only (null/absent for football): games left this week, value of a locked slot, projected minutes. */
  games?: number | null;
  ev_lock?: number | null;
  min?: number | null;
}

export interface ProjectionsResponse {
  season: number;
  week: number;
  scoring: string;
  /** Football: when the injury news was last fetched (UTC ISO). */
  injury_updated_at?: string | null;
  players: PlayerRow[];
}

export interface Breakdown {
  team: { implied: number | null; game_total: number | null };
  role: { target_share: number | null; carry_share: number | null; pass_share: number | null; p_play: number | null };
  volume: { targets: number | null; rush_att: number | null; pass_att: number | null };
  efficiency: {
    catch_rate: number | null;
    yards_per_target: number | null;
    yards_per_carry: number | null;
    yards_per_attempt: number | null;
    rec_td_per_target: number | null;
    rush_td_per_carry: number | null;
    pass_td_rate: number | null;
  };
}

export interface GameLogRow {
  season: number;
  /** Null for some basketball rows (they carry `date` instead). */
  week: number | null;
  /** Basketball: game date (YYYY-MM-DD) and box-score line. */
  date?: string | null;
  minutes?: number | null;
  pts?: number | null;
  reb?: number | null;
  ast?: number | null;
  stl?: number | null;
  blk?: number | null;
  tov?: number | null;
  tpm?: number | null;
  team: string | null;
  opp: string | null;
  points: number | null;
  model_proj?: number | null;
  pass_att: number | null;
  pass_yds: number | null;
  pass_td: number | null;
  pass_int: number | null;
  rush_att: number | null;
  rush_yds: number | null;
  rush_td: number | null;
  targets: number | null;
  rec: number | null;
  rec_yds: number | null;
  rec_td: number | null;
}

export interface PlayerDetail {
  season: number;
  week: number;
  scoring: string;
  injury_updated_at?: string | null;
  player: PlayerRow;
  breakdown: Breakdown;
  game_log: GameLogRow[];
  /** Basketball only. */
  nba?: NbaPlayerExtra;
}

// ----------------------------------------------------------------------------- leagues

export interface LineupRow {
  slot: string;
  player_id: string | null;
  name: string;
  position: string | null;
  team: string | null;
  opp: string | null;
  proj: number | null;
  actual: number | null;
  p10: number | null;
  p90: number | null;
  injury: string | null;
  locked: boolean;
  matched: boolean;
  starter?: boolean;
}

export interface MatchupSide {
  team_id: string;
  name: string;
  owner: string | null;
  proj: number;
  p10: number;
  p90: number;
  win: number | null;
  lineup: LineupRow[];
}

export interface Histogram {
  edges: number[];
  a: number[];
  b: number[];
}

export interface LeagueMatchup {
  a: MatchupSide;
  b: MatchupSide;
  margin_sd: number;
  hist: Histogram;
  is_mine: boolean;
}

export interface TeamRef {
  team_id: string;
  name: string;
  owner: string | null;
}

export interface LeagueDetail {
  key: string;
  name: string;
  platform: string;
  season: number;
  week: number;
  scoring: string;
  unmapped: string[];
  lineup_slots: string[];
  my_team_id: string | null;
  teams: TeamRef[];
  matchups: LeagueMatchup[];
}

export interface OptPlayer {
  player_id: string;
  name: string;
  position: string;
  team: string | null;
  opp: string | null;
  proj: number;
  actual: number | null;
  p10: number;
  p90: number;
  injury: string;
}

export interface OptLineupRow {
  slot: string;
  name: string;
  pos: string | null;
  team: string | null;
  opp: string | null;
  proj: number | null;
  actual: number | null;
  p10: number | null;
  p90: number | null;
  injury: string | null;
  change: string | null;
}

export interface OptRosterRow {
  player_id: string;
  name: string;
  position: string;
  slot: string;
  team: string | null;
  opp: string | null;
  proj: number;
  actual: number | null;
  p10: number;
  p90: number;
  injury: string;
  injury_info?: InjuryInfo | null;
  immovable: boolean;
}

export interface OptSummary {
  proj: number;
  win: number | null;
}

export interface OptimizerResponse {
  key: string;
  season: number;
  week: number;
  team_id: string;
  team: string;
  opponent: string | null;
  opponent_proj: number | null;
  objective: "max_win" | "max_points";
  injury_updated_at?: string | null;
  current: OptSummary;
  optimized: OptSummary;
  max_points: OptSummary;
  variance_trade: boolean;
  moves: { in: OptPlayer | null; out: OptPlayer | null }[];
  lineup: OptLineupRow[];
  roster: OptRosterRow[];
}

export interface CustomMatchupResponse {
  win_a: number;
  mean_a: number;
  mean_b: number;
  pct_a: Record<string, number>;
  pct_b: Record<string, number>;
  margin_sd: number;
  hist: Histogram;
  a: PlayerRow[];
  b: PlayerRow[];
}

// ----------------------------------------------------------------------------- model

export interface MetricRow {
  position: string;
  n: number;
  mae: number;
  rmse: number;
  bias: number;
  r: number;
  baseline_mae: number;
  baseline_r: number;
  "mae_improvement_%": number;
}

export interface CoverageRow {
  position: string;
  n: number;
  "in_80%_band": number;
  "in_50%_band": number;
  below_p10: number;
  above_p90: number;
}

export interface ReliabilityBin {
  bin: string;
  pred: number;
  actual: number;
  n: number;
}

export interface CalibrationSeries {
  brier: number;
  log_loss: number;
  reliability: ReliabilityBin[];
}

export interface ModelReport {
  params: Record<string, number | boolean>;
  tune_metrics: MetricRow[];
  holdout_metrics: MetricRow[];
  holdout_by_season: { season: number; mae: number; baseline_mae: number }[];
  holdout_coverage: CoverageRow[];
  win_calibration: Record<string, CalibrationSeries>;
  n_synthetic_matchups: number;
  correlations: Record<string, { r: number; n: number }>;
  tune_seasons: number[];
  holdout_seasons: number[];
  methodology_md: string;
}

export interface WaiverWeek {
  proj: number;
  p10?: number | null;
  p90?: number | null;
  opp: string | null;
  locked?: boolean;
  /** Projected points your best lineup gains that week (after the drop, if any). */
  gain: number;
  /** Lineup slot he would start in, or null if he would sit on your bench. */
  slot: string | null;
  /** Who he pushes out of that lineup ("empty slot" when it was unfilled). */
  bumps: string | null;
}

export interface WaiverPlayer {
  player_id: string;
  name: string;
  position: string;
  team: string | null;
  headshot: string | null;
  injury: string;
  trending: number;
  status: "free agent" | "waivers";
  /** Who adding him drops (platform id): the table's drop, or for a D/ST or K your weakest one. */
  drop: string | null;
  waivers_until: number | null;
  gain: number;
  weeks: Record<string, WaiverWeek>;
  form: number | null;
  season_ppg: number | null;
  games: number;
}

export interface WaiverRosterRow {
  platform_id: string;
  player_id: string | null;
  name: string;
  position: string;
  slot: string;
  keep_score: number;
  droppable: boolean;
  lineup_cost: number | null;
  season_ppg: number | null;
  weeks: Record<string, number>;
  starts: number[];
  /** Drop advisor (ffproj/drops.py), null when the season context was unavailable. */
  keep: number | null;
  lineup_ros: number | null;
  lineup_playoffs: number | null;
  trade_value: number | null;
  /** A free agent who projects at least as well, if any. */
  replacement: string | null;
  why: string | null;
}

export interface WaiversResponse {
  key: string;
  name: string;
  platform: string;
  season: number;
  week: number;
  team_id: string;
  team: string;
  teams: { team_id: string; name: string; owner: string }[];
  waiver_type: string | null;
  faab_budget: number | null;
  faab_left: number | null;
  waiver_priority: number | null;
  roster_size: number | null;
  weeks: number[];
  open_spots: number | null;
  /** platform id of the player dropped in every evaluation (null = no drop). */
  drop: string | null;
  /** "season": the auto drop is the drop advisor's pick; "two_weeks": the fallback (lineup cost now). */
  drop_basis: "season" | "two_weeks";
  /** Up to 3 drop candidates, best first (platform ids); the first is `drop`. Empty with an open roster spot. */
  drop_options: string[];
  drop_cost: Record<string, number>;
  players: WaiverPlayer[];
  roster: WaiverRosterRow[];
  /** FAAB advice (ffproj.faab) in FAAB leagues; null elsewhere or when the season view can't load. */
  faab: FaabAdvice | null;
}

export interface FaabRival {
  team_id: string;
  name: string;
  /** Lineup points per remaining week he'd add to this team. */
  gain_ppw: number;
  faab_left: number | null;
}

export interface FaabRoleTrend {
  kind: "snap" | "carry" | "target";
  label: string;
  from: number;
  to: number;
  /** Median share of a jump like this still there a month later (research backtest). */
  kept: number;
  jumps: { kind: string; label: string; from: number; to: number }[];
  why: string;
}

/** Expected winning bid in dollars (10th / 50th / 90th percentile) and as shares of the budget. */
export interface FaabPrice {
  lo: number;
  mid: number;
  hi: number;
  share: { lo: number; mid: number; hi: number };
}

export interface FaabPlayerAdvice {
  player_id: string;
  /** Rest-of-season lineup points he adds to you (playoff weeks weighted). */
  ros_gain: number;
  gain_ppw: number;
  /** Other teams that would start him. */
  rivals: FaabRival[];
  richer_rivals: number;
  /** Null for D/ST, K, or when the price model isn't available. */
  price: FaabPrice | null;
  trend: FaabRoleTrend | null;
  /** Lineup points he adds over the waiver table's next weeks (null if not on the table). */
  soon_gain: number | null;
  why: string;
}

export interface FaabHistory {
  n_won: number;
  n_lost: number;
  median: number;
  mean: number;
  max: number;
  share_median: number | null;
  top: { week: number; player_id: string | null; name: string | null; team: string; bid: number }[];
  by_position: Record<string, { n: number; median: number; max: number; contested: number }>;
}

export interface FaabAdvice {
  players: Record<string, FaabPlayerAdvice>;
  weeks: number;
  budget: number | null;
  league_type: string | null;
  /** How the price model did with whole leagues held out (artifacts/faab_price.json). */
  price_model: { claims: number; leagues: number; median_abs_error_pct: number; rank_corr: number; within_2_pct: number; coverage_10_90: number } | null;
  history: FaabHistory | null;
}

// ---------------------------------------------------------------------------- today

export interface TodayPlayer {
  player_id: string | null;
  platform_id?: string | null;
  name: string;
  position: string | null;
  team?: string | null;
  proj?: number | null;
  injury?: string | null;
}

export interface TodayMove {
  id: string;
  kind: "lineup" | "pickup" | "stream";
  title: string;
  detail: string;
  position: string;
  player: TodayPlayer | null;
  out: TodayPlayer | null;
  /** Change in this week's win chance. */
  win_delta: number | null;
  /** Change in title odds. */
  title_delta: number | null;
  /** The ranking number, in the response's unit. */
  value: number;
  /** Projected points: this week for lineup moves, the next weeks for pickups, the plan window for streams. */
  points: number;
  ros_points?: number;
  injury_swap?: boolean;
  /** Two player ids to open in Start/Sit. */
  compare: string[] | null;
  /** Expected FAAB price (pickups in FAAB leagues). */
  price?: FaabPrice | null;
  trend?: FaabRoleTrend | null;
  alternatives?: { id: string; kind: string; title: string; detail: string; value: number; title_delta: number | null; win_delta: number | null }[];
}

export interface TodayResponse {
  key: string;
  name: string;
  platform: string;
  season: number;
  week: number;
  team_id: string;
  team: string;
  opponent: string | null;
  proj: number;
  opponent_proj: number | null;
  optimized_proj: number;
  win: number | null;
  optimized_win: number | null;
  unit: "title" | "win";
  unit_why: string | null;
  title: number | null;
  playoff: number | null;
  leverage: number | null;
  n_sims: number | null;
  /** How many moves the page shows before "More". */
  top: number;
  waiver_type: string | null;
  faab_left: number | null;
  moves: TodayMove[];
  done: { id: string; kind: string; title: string; at: string }[];
  changes: PlayerChange[];
  notes: string[];
}

// ---------------------------------------------------------------------------- league analyzer

export interface AnalysisTeam {
  team_id: string;
  name: string;
  owner: string;
  is_mine: boolean;
  // Completed weeks
  wins: number;
  losses: number;
  ties: number;
  pf: number;
  pa: number;
  /** Best lineup each week's roster could have started (null when the platform gives no per-player points). */
  max_pf: number | null;
  /** pf / max_pf */
  efficiency: number | null;
  /** All-play: record had the team played every other team every week. */
  ap_wins: number;
  ap_losses: number;
  ap_ties: number;
  /** All-play expected wins. luck = actual wins - exp_wins. */
  exp_wins: number;
  luck: number | null;
  avg_pf: number | null;
  avg_pa: number | null;
  /** Average score over the last 3 completed weeks. */
  form: number | null;
  high: number | null;
  low: number | null;
  // Simulated rest of season
  proj_wins: number;
  wins_p10: number;
  wins_p90: number;
  proj_pf: number;
  playoff_pct: number;
  /** null when the bracket has no byes. */
  bye_pct: number | null;
  final_pct: number;
  champ_pct: number;
  last_pct: number;
  /** P(final seed = k+1), length = n_teams. */
  seed_dist: number[];
  /** Mean projected best-lineup points per remaining week. */
  strength: number | null;
  /** Mean projected points of remaining regular-season opponents. */
  sos: number | null;
  weekly_proj: Record<string, number>;
}

export interface AnalysisResponse {
  key: string;
  name: string;
  platform: string;
  season: number;
  week: number;
  my_team_id: string | null;
  n_teams: number;
  reg_season_end: number;
  playoff_teams: number;
  playoff_weeks: number[];
  byes: number;
  median_game: boolean;
  has_divisions: boolean;
  seeding: "record" | "points";
  has_max_pf: boolean;
  n_sims: number;
  weeks_played: number;
  teams: AnalysisTeam[];
  /** Completed weeks: team_id -> points. */
  weekly: { week: number; scores: Record<string, number> }[];
  /** Remaining regular-season pairings by week. */
  schedule: Record<string, [string, string][]>;
}

// ---------------------------------------------------------------------------- player values

export interface PlayerValue {
  player_id: string;
  name: string;
  position: string;
  team: string | null;
  injury: string;
  headshot: string | null;
  /** team_id of the fantasy team that rosters him, null = free agent. */
  owner: string | null;
  /** Expert-blended projected points for the rest of the season (this league's scoring). */
  ros_pts: number | null;
  ros_ppg: number | null;
  games: number | null;
  this_week: number | null;
  /** OUR VALUE: ROS points above the starter line at his position (where league-wide starting jobs run out). */
  value: number | null;
  /** Same, fantasy playoff weeks only. */
  playoff_value: number | null;
  /** Starter line (points per game) at his position in this league. */
  replacement: number | null;
  value_rank: number | null;
  pos_value_rank: number | null;
  /** FantasyCalc trade value (redraft, this league's shape). */
  fc_value: number | null;
  fc_rank: number | null;
  fc_trend: number | null;
  /** FantasyPros ROS expert consensus. */
  ecr_pos_rank: number | null;
  ecr_ovr_rank: number | null;
  ecr_sd: number | null;
  /** Expert rank put on FantasyCalc's scale (the experts' k-th RB = FantasyCalc's k-th RB value). */
  ecr_value: number | null;
  /** MARKET VALUE: FantasyCalc, or the expert value when FantasyCalc does not list him. */
  market: number | null;
  market_src: "fantasycalc" | "experts" | null;
  /** Market value expressed on our points scale (by rank). */
  market_pts: number | null;
  market_rank: number | null;
  /** value - market_pts: + = market underrates him (buy), - = overrates (sell). */
  gap: number | null;
}

export interface ValueCompare {
  overall: Record<string, number | null>;
  by_position: Record<string, Record<string, number | null>>;
}

export interface BacktestSummary {
  seasons: number[];
  asof_weeks: number[];
  by_position: Record<string, number | string>[];
  overall: Record<string, number>;
  blend: {
    by_position: { position: string; w_ecr: number; rho: number; mae: number }[];
    skill: { w_ecr: number; rho: number; mae: number }[];
    half_beats_ours: number;
    half_beats_experts: number;
    splits: number;
  } | null;
}

export interface ValuesResponse {
  key: string;
  name: string;
  season: number;
  week: number;
  my_team_id: string | null;
  weeks: number[];
  playoff_weeks: number[];
  teams: { team_id: string; name: string; owner: string }[];
  replacement: Record<string, number> | null;
  scoring: string;
  superflex: boolean;
  market: {
    fantasycalc: { numQbs: number; numTeams: number; ppr: number } | null;
    fantasycalc_players: number;
    ecr_date: string | null;
    ecr_players: number;
  };
  compare: ValueCompare;
  backtest: BacktestSummary | null;
  players: PlayerValue[];
}

// ---------------------------------------------------------------------------- trade calculator

export interface RosterValueRow {
  platform_id: string;
  player_id: string | null;
  name: string;
  position: string;
  slot: string;
  value: number | null;
  market: number | null;
  market_pts: number | null;
  ros_pts: number | null;
  this_week: number | null;
  injury: string | null;
  team: string | null;
  ecr_pos_rank: number | null;
  fc_value: number | null;
  gap: number | null;
}

export interface RostersResponse {
  key: string;
  name: string;
  season: number;
  week: number;
  my_team_id: string | null;
  roster_size: number | null;
  teams: { team_id: string; name: string; owner: string; players: RosterValueRow[] }[];
}

export interface TradeIn {
  team_id?: string | null;
  partner_id: string;
  give: string[];
  get: string[];
  sims?: number;
}

export interface TradeWeekView {
  week: number;
  opponent: string | null;
  proj_before: number;
  proj_after: number;
  win_before: number | null;
  win_after: number | null;
}

export interface TradeTeamView {
  this_week?: TradeWeekView;
  next_week?: TradeWeekView;
  ros: {
    proj_before: number;
    proj_after: number;
    reg_before: number;
    reg_after: number;
    playoffs_before: number;
    playoffs_after: number;
    weekly: { week: number; before: number; after: number }[];
  };
  season: {
    proj_wins_before: number;
    proj_wins_after: number;
    playoff_pct_before: number;
    playoff_pct_after: number;
    champ_pct_before: number;
    champ_pct_after: number;
    bye_pct_before: number | null;
    bye_pct_after: number | null;
  };
}

export interface TradeSidePlayer {
  platform_id: string;
  player_id: string | null;
  name: string;
  position: string;
  locked_this_week: boolean;
  value: number | null;
  market: number | null;
  market_pts: number | null;
  ros_pts: number | null;
}

export interface TradeSide {
  players: TradeSidePlayer[];
  value: number;
  market: number;
  market_pts: number;
}

export type TradeFlag = "win_now_costs_later" | "costs_now_helps_later" | "win_win" | "bad_for_you";

export interface TradeResponse {
  me: string;
  partner: string;
  you_get: TradeSide;
  you_give: TradeSide;
  /** team_id -> names of bench players that team must drop to stay under the roster limit. */
  dropped: Record<string, string[]>;
  /** Free agents picked up with open roster spots (team id -> names). */
  added?: Record<string, string[]>;
  teams: Record<string, TradeTeamView>;
  team_names: Record<string, string>;
  /** Each side's view of the deal, valued for its own roster (team id -> view). */
  acceptance?: Record<string, SideAcceptance> | null;
  verdict: {
    this_week_win_delta: number | null;
    ros_points_delta: number;
    playoff_delta: number;
    title_delta: number;
    partner_ros_points_delta: number;
    partner_title_delta: number;
    /** (market you get - market you give) / larger side: + = you win the trade on market value. */
    market_edge: number;
    value_edge: number;
    flags: TradeFlag[];
    partner_likely: "yes" | "maybe" | "no";
  };
  n_sims: number;
}

// ---------------------------------------------------------------------------- team needs

export type RosterRole = "starter" | "flex" | "superflex" | "bench";

/** A player moving in a trade, as one team sees him: his role there and value to that roster (share of market). */
export interface AcceptPlayer {
  name: string | null;
  position?: string;
  role: RosterRole;
  fit: number;
}

export interface SideAcceptance {
  /** Value to this roster of what it gets / of what it sends (>= 1: it gains by its own needs). */
  ratio: number;
  value_in: number;
  value_out: number;
  gets: AcceptPlayer[];
  sends: AcceptPlayer[];
}

export interface NeedsPosition {
  starter_ppw: number;
  upgrade_ppw: number;
  fragility_ppw: number;
  starters: number;
  dedicated: number;
  rank: number;
  /** Upgrade value above the league's median team at this position. */
  need: number;
}

export interface NeedsPlayer {
  player_id: string;
  name: string | null;
  position: string;
  role: RosterRole;
  start_share: number;
  replaceability: number;
  fit: number;
  loss_ppw: number;
  market: number | null;
}

export interface TeamNeeds {
  team_id: string;
  name: string;
  lineup_ppw: number;
  needs: string[];
  strengths: string[];
  surplus: string[];
  flex_mix: Record<string, number>;
  positions: Record<string, NeedsPosition>;
  players: NeedsPlayer[];
}

export interface NeedsResponse {
  key: string;
  season: number;
  week: number;
  n_teams: number;
  my_team_id: string | null;
  superflex: boolean;
  teams: TeamNeeds[];
}

// ---------------------------------------------------------------------------- trade finder

export type FindMode = "only" | "package";
export type FindFairness = "realistic" | "win_win" | "market";
export type FindDepth = "quick" | "standard" | "deep";
export type Objective = "this_week" | "playoff_odds" | "champ_odds" | "ros" | "playoff_pts" | "floor" | "ceiling";
export type ObjectiveLevel = "off" | "protect" | "want" | "priority";

export interface TradeFindIn {
  team_id?: string | null;
  marked: string[];
  mode: FindMode;
  must_all: boolean;
  objectives: Partial<Record<Objective, ObjectiveLevel>>;
  depth: FindDepth;
  fairness: FindFairness;
  max_give: number;
  max_get: number;
  partners?: string[] | null;
  want?: string[] | null;
  /** Hide deals the partner would likely turn down. */
  likely_only?: boolean;
}

export interface MetricDelta {
  before: number | null;
  after: number | null;
  delta: number | null;
}

export type FoundMetrics = Record<Objective | "this_week_pts" | "bye_odds" | "proj_wins", MetricDelta>;

export interface FoundPlayer {
  platform_id: string;
  player_id?: string | null;
  name: string;
  position: string;
  value?: number | null;
  market?: number | null;
  locked_this_week?: boolean;
}

export interface FoundTrade {
  partner: string;
  give: FoundPlayer[];
  get: FoundPlayer[];
  score: number;
  me: FoundMetrics;
  them: FoundMetrics;
  market_give: number;
  market_get: number;
  market_edge: number;
  value_edge: number;
  dropped: Record<string, string[]>;
  added: Record<string, string[]>;
  win_win: boolean;
  variants: { out: string; in: string; score: number }[];
  accept: FoundAccept | null;
}

/** Will the partner accept: what each player is worth to his roster, and the verdict. */
export interface FoundAccept {
  likely: "yes" | "maybe" | "no";
  ratio: number;
  value_in: number;
  value_out: number;
  they_get: AcceptPlayer[];
  they_give: AcceptPlayer[];
  gain_ppw: number;
  loss_ppw: number;
  needs: string[];
  fills: string[];
}

export interface FoundScenario {
  score: number;
  me: FoundMetrics;
  trades: { partner: string; give: FoundPlayer[]; get: FoundPlayer[]; them: FoundMetrics; market_edge: number; accept: FoundAccept | null }[];
  dropped: Record<string, string[]>;
  added: Record<string, string[]>;
}

export interface TradeFindResponse {
  me: string;
  week: number;
  has_matchup: boolean;
  trades: FoundTrade[];
  scenarios: FoundScenario[];
  searched: number;
  simulated: number;
  n_sims: number;
  packages: number;
  levels: Partial<Record<Objective, ObjectiveLevel>>;
  team_names: Record<string, string>;
}

// ---------------------------------------------------------------------------- lineup alerts

export interface AlertPlayer {
  player_id: string;
  name: string;
  position: string;
  team: string | null;
  proj: number | null;
}

export interface LineupAlert {
  id: string;
  level: "out" | "doubtful" | "questionable";
  status: string;
  source: string;
  player: AlertPlayer & { slot: string };
  detail: string | null;
  kickoff: string | null;
  minutes_to_kickoff: number | null;
  bench: AlertPlayer | null;
  free_agent: AlertPlayer | null;
  league_key: string;
  league_name: string;
  team_name: string;
}

export interface AlertsResponse {
  checked_at: string | null;
  season: number;
  week: number;
  alerts: LineupAlert[];
  errors: string[];
  next_kickoff: string | null;
  interval: number;
  polling: boolean;
}

// ---------------------------------------------------------------------------- start/sit duel (ffproj/duel.py)

export type DuelGoal = "win" | "points" | "floor";

export interface DuelCandidate {
  player_id: string;
  name: string;
  position: string;
  team: string | null;
  opp: string | null;
  injury: string;
  proj: number;
  p10: number;
  p90: number;
  on_roster: boolean;
  starting: boolean;
  /** Chance to win the matchup with this player in the slot (null without an opponent). */
  win: number | null;
  team_proj: number;
  team_p10: number;
  team_p90: number;
  /** Bench players who fill the other spots the sitting candidates leave open. */
  fills: string[];
}

export interface DuelVerdict {
  player_id: string;
  runner_up: string;
  gap: number;
  se: number | null;
  toss_up: boolean;
  reason: string;
}

export interface DuelResponse {
  key: string;
  season: number;
  week: number;
  team_id: string;
  team: string;
  slot: { index: number; name: string };
  slots: { index: number; name: string }[];
  opponent: string | null;
  goal: DuelGoal;
  candidates: DuelCandidate[];
  verdict: Partial<Record<DuelGoal, DuelVerdict>>;
  /** h2h[a][b] = share of simulated weeks a outscores b. */
  h2h: Record<string, Record<string, number>>;
  hist: { edges: number[]; counts: Record<string, number[]> };
  n_sims: number;
}

// ---------------------------------------------------------------------------- what changed (ffproj/changes.py)

export interface ChangePart {
  key: string;
  label: string;
  points: number;
  from: number | null;
  to: number | null;
  unit: "pct" | "num" | "pts" | "factor" | null;
}

export interface PlayerChange {
  player_id: string;
  name: string;
  position: string;
  team: string | null;
  opp: string | null;
  injury: string;
  injury_from: string;
  proj_from: number;
  proj_to: number;
  delta: number;
  /** Shapley split of `delta`, largest first; sums to `delta`. */
  parts: ChangePart[];
  triggers: string[];
  headshot?: string | null;
  group?: "mine" | "opponent" | "free_agent";
}

export interface ChangesResponse {
  season: number;
  week: number;
  scoring: string;
  n_snapshots: number;
  tracking_since: string | null;
  from: string | null;
  to: string | null;
  min_change: number;
  hidden: number;
  changes: PlayerChange[];
}

export interface PlayerHistoryResponse {
  season: number;
  week: number;
  points: { ts: string; proj: number; injury: string }[];
}

// ---------------------------------------------------------------------------- playoff lens (ffproj/playoffs.py)

/** 1 = well above the position's starter level that week ... 5 = well below (or a bye). */
export type Tier = 1 | 2 | 3 | 4 | 5;

export interface LensCell {
  proj: number;
  opp: string | null;
  bye: boolean;
  injury: string;
  /** In your best lineup that week. */
  start: boolean;
  /** The game has a Vegas line (otherwise the projection uses average game environments). */
  lined: boolean;
  tier: Tier;
}

export interface LensPlayer {
  player_id: string;
  name: string;
  position: string;
  team: string | null;
  slot: string;
  weeks: Record<string, LensCell>;
  total: number;
  starts: number;
}

export interface LensTarget {
  player_id: string;
  name: string;
  position: string;
  team: string | null;
  playoff_pts: number;
  /** Points your best playoff-week lineups gain with him, summed. */
  gain: number;
  gain_by_week: Record<string, number>;
  owner_id: string | null;
  owner: string | null;
  platform_id: string | null;
  market: number | null;
  value: number | null;
  /** Points added per 1,000 of trade-market value; null for free agents or no market. */
  per_1k: number | null;
}

export interface PlayoffLensResponse {
  key: string;
  season: number;
  week: number;
  team_id: string;
  team: string;
  teams: TeamRef[];
  my_team_id: string | null;
  reg_season_end: number;
  weeks: { week: number; round: string; lined: boolean }[];
  players: LensPlayer[];
  lineups: { week: number; round: string; total: number; lined: boolean; slots: { slot: string; player_id: string | null; name: string | null; proj: number | null }[] }[];
  problems: { week: number; round: string; player_id: string; name: string; text: string }[];
  weakest: { slot: string; avg: number; level: number } | null;
  targets: LensTarget[];
  slots: string[];
}

// ---------------------------------------------------------------------------- streaming planner (ffproj/streaming.py)

export type StreamCost = "free" | "cheap" | "precious";

export interface StreamCell {
  proj: number;
  opp: string | null;
  bye: boolean;
  final: boolean;
  tier: Tier;
  lined: boolean;
  /** D/ST only: the opponent's implied points. */
  opp_implied: number | null;
}

export interface StreamRow {
  player_id: string;
  name: string;
  team: string | null;
  injury: string;
  headshot: string | null;
  mine: boolean;
  weeks: Record<string, StreamCell>;
  total: number;
  waivers_until: number | null;
}

export interface StreamSegment {
  player_id: string;
  name: string;
  from_week: number;
  to_week: number;
  points: number;
  add: boolean;
}

export interface StreamingResponse {
  key: string;
  season: number;
  week: number;
  team_id: string;
  team: string;
  positions: string[];
  position: string;
  /** "swap": one spot changes hands (D/ST, K). "keep": your TE/QB stays; a streamer covers the weeks he loses. */
  mode: "swap" | "keep";
  cost: StreamCost;
  costs: Record<StreamCost, number>;
  weeks: { week: number; lined: boolean }[];
  current: string | null;
  move_cost: number;
  rows: StreamRow[];
  plan: StreamSegment[];
  /** Week -> the player who plays that week under the plan. */
  starts: Record<string, string | null>;
  moves: number;
  plan_pts: number;
  hold_pts: number;
  gain: number;
  net_gain: number;
  summary: string;
  /** Who makes room for the plan's first pickup (null = no pickup in the plan). */
  drop: { platform_id: string | null; name: string | null; position: string | null; why: string; open_spot: boolean } | null;
}

// ---------------------------------------------------------------------------- receipts

export interface ReceiptPlayer {
  player_id: string;
  platform_id: string;
  name: string;
  position: string;
  proj: number;
  actual: number;
  late_scratch: boolean;
}

/** One place your lineup differed from the model's: you started `started` where the model had `over`. */
export interface ReceiptCall {
  started: ReceiptPlayer | null;
  over: ReceiptPlayer | null;
  proj_gap: number;
  real_gap: number;
  result: "paid_off" | "cost" | "even";
}

export type ReceiptVerdict = "same" | "good_win" | "good_loss" | "poor_win" | "poor_loss_cost" | "poor_loss";

export interface ReceiptWeek {
  week: number;
  team_id: string;
  opponent: string | null;
  opponent_name: string | null;
  proj_started: number;
  proj_model: number;
  act_started: number;
  act_model: number;
  act_best: number;
  opp_total: number | null;
  win_started: number | null;
  win_model: number | null;
  won: number | null;
  same_lineup: boolean;
  given_up: number;
  grade: string;
  proj_gap: number;
  real_gap: number;
  bench: number;
  verdict: ReceiptVerdict;
  verdict_text: string;
  calls: ReceiptCall[];
}

export interface ReceiptSeason {
  team_id: string;
  name: string;
  rank: number;
  weeks: number;
  given_up: number;
  grade: string;
  proj_gap: number;
  real_gap: number;
  bench: number;
  wins: number;
  losses: number;
  ties: number;
  vs_model: { you: number; model: number; same: number };
  same_lineup: number;
  losses_cost: number;
}

export interface ReceiptPickupPlayer {
  platform_id: string;
  player_id: string | null;
  name: string;
  position: string;
}

export interface ReceiptPickup {
  player: ReceiptPickupPlayer;
  drop: ReceiptPickupPlayer | null;
  week: number;
  type: "waiver" | "free_agent";
  bid: number | null;
  weeks: number;
  complete: boolean;
  proj_add: number | null;
  proj_drop: number | null;
  edge_proj: number | null;
  add_pts: number;
  drop_pts: number;
  edge_real: number;
  started_pts: number;
  starts: number;
  result: "paid_off" | "cost" | "even";
}

export interface ReceiptsResponse {
  key: string;
  name: string;
  platform: string;
  season: number;
  week: number;
  team_id: string;
  team: string;
  teams: { team_id: string; name: string; owner: string }[];
  season_summary: ReceiptSeason | null;
  /** Newest first. */
  weeks: ReceiptWeek[];
  /** Every manager, least win chance given up first. */
  league: ReceiptSeason[];
  pickups: ReceiptPickup[];
  horizon: number;
  n_sims: number;
  missing_weeks: number[];
}

export interface ReceiptPastSeason extends ReceiptSeason {
  season: number;
  league: string;
  /** Teams in the league that season. */
  teams: number;
  /** The league's median manager that season. */
  league_given_up: number | null;
}

export interface ReceiptsBaselineResponse {
  key: string;
  team_id: string;
  /** Newest first; only seasons the projection model never saw while it was tuned. */
  seasons: ReceiptPastSeason[];
  baseline: { seasons: number; weeks: number; given_up: number; grade: string; proj_gap: number; real_gap: number } | null;
  /** Earlier seasons found but not graded (before the model's holdout, or your team couldn't be matched). */
  skipped: number[];
}

// ----------------------------------------------------------------------------- basketball (GET /api/nba/*)
// Captured from real responses (docs/NBA_API.md). Times are naive ISO strings in US Eastern.

/** ESPN / NBA-report injury news for one player (docs/NBA_API.md "Injury news"); null on the player when healthy. */
export interface NbaInjuryInfo {
  status_label: string;
  status: string;
  detail: string | null;
  body_part: string | null;
  return_date: string | null;
  news: string | null;
  /** UTC ISO ("...Z"). */
  news_time: string | null;
  source: string | null;
  source_label: string | null;
  reason: string | null;
  minutes_cap: { cap: number; games: number; why?: string | null } | null;
}

/** Fields every NBA advice response carries about its injury data and the players it could not match. */
export interface NbaInjuryMeta {
  injury_updated_at?: string | null;
  injury_stale?: boolean | null;
  unmatched?: { rostered: string[]; free_agents: string[]; n_rostered: number; n_free_agents: number } | null;
}

export interface NbaPlayerRef {
  id: string;
  name: string;
  team: string | null;
  positions: string[];
  injury: string | null;
  injury_info?: NbaInjuryInfo | null;
}

export type NbaGameStatus = "final" | "live" | "no_box" | "future";

export interface NbaProj { mean: number; p10: number; p90: number }

export interface NbaGame {
  game_id: string;
  date: string;
  tip: string;
  opp: string;
  home: boolean;
  status: NbaGameStatus;
  points: number | null;
  /** He was in a starting slot during this game (inferred). */
  started: boolean;
  /** Running total of a live game, when known. */
  partial: number | null;
  /** Live game: share of the game still to play (ESPN clock), else null. */
  frac_left?: number | null;
  p_play: number | null;
  proj: NbaProj | null;
}

export interface NbaLockedGame extends NbaGame {
  source: "inferred" | "manual";
  confidence: "exact" | "approximate" | "likely" | "recorded";
  inferred: boolean;
  note: string;
}

/** "unknown" is coded defensively: the backend may mark a possible lock it cannot confirm. */
export type NbaSlotState = "locked" | "pending" | "live" | "open" | "empty" | "unknown";

export interface NbaSlot {
  index: number;
  slot: string;
  player: NbaPlayerRef | null;
  state: NbaSlotState;
  credited: number;
  locked_game: NbaLockedGame | null;
  games: NbaGame[];
  notes: string[];
  /** Set when Sleeper still shows an earlier score but a lock cannot be concluded yet. */
  lock_question?: string | null;
  lock_certainty?: "sure" | "inferred" | "unknown";
}

export interface NbaRecommendation {
  slot_index: number;
  slot: string;
  player_id: string;
  name: string;
  game: NbaGame;
  score: number;
  action: "LOCK" | "WAIT";
  ev_action: "LOCK" | "WAIT";
  p_win_lock: number;
  p_win_wait: number;
  p_win_defer: number;
  ev_lock: number;
  ev_wait: number;
  v_next: number;
  /** His next tipoff; null when no game is left (locking only secures the slot). */
  deadline: string | null;
  reason: string;
  /** Optional (backend may add): true when the "did you already lock it?" prompt applies to this card. */
  ask_lock?: boolean;
  lock_question?: string | null;
  lock_certainty?: "sure" | "inferred" | "unknown";
}

export interface NbaTotal { mean: number; sd: number; q05: number; q25: number; q50: number; q75: number; q95: number }

export interface NbaTeamSide { roster_id: string; name: string; banked: number }

export interface NbaLineupPick { slot_index: number; slot: string; player_id: string; name: string }

export interface NbaBenchPlayer { player: NbaPlayerRef; games: NbaGame[] }

export interface NbaLockinResponse extends NbaInjuryMeta {
  league: string;
  season: number;
  week: number;
  now: string;
  me: NbaTeamSide;
  opponent: NbaTeamSide;
  p_win: number;
  total: NbaTotal;
  opp_total: NbaTotal;
  slots: NbaSlot[];
  opponent_slots: NbaSlot[];
  recommendations: NbaRecommendation[];
  lineup: { day: string | null; slots: NbaLineupPick[] };
  bench: NbaBenchPlayer[];
  warnings: string[];
  freshness: {
    box_through: string | null;
    model_fitted_on: string | null;
    n_sim: number;
    advise_seconds: number;
    box_sources: string[];
    games_missing_box: string[];
    /** Seconds since the server built these numbers (at the moment of the response), and when. */
    age_seconds?: number;
    built_at?: string;
    stale?: boolean;
  };
}

export interface NbaLockIn {
  league: string;
  player_id: string;
  game_date: string;
  week?: number | null;
  points?: number | null;
}

export interface NbaUndoLockResponse {
  ok: boolean;
  removed: { week: number; slot: string; player_id: string; game_date: string; points: number }[];
}

export interface NbaLockResponse {
  ok: boolean;
  lock: { week: number; slot: string; player_id: string; game_date: string; points: number };
}

export interface NbaUpcomingGame {
  game_id: string;
  tipoff: string;
  opp: string;
  home: boolean;
  p_play: number;
  mean: number;
  p10: number;
  p90: number;
  events: { dd: number; td: number; p40: number; p50: number };
}

export interface NbaPlayerExtra { upcoming: NbaUpcomingGame[]; ev_lock: number | null; games: number }

// ----------------------------------------------------------------------------- basketball: /matchup and /waivers
// Fields marked optional are ones the backend may add later (protected drops, claim priority).

export type NbaMatchupState = "locked" | "pending" | "live" | "open" | "unknown" | "empty";

export interface NbaMatchupSlot {
  index: number;
  slot: string;
  player: NbaPlayerRef | null;
  state: NbaMatchupState;
  banked: number;
  locked_game: NbaLockedGame | null;
  remaining_games: NbaGame[];
  lock_question?: string | null;
  /** Opponent only, when the slot is pending: what the base policy expects. */
  base_call?: { action?: "LOCK" | "WAIT"; expected_action?: "LOCK" | "WAIT" } | "LOCK" | "WAIT" | null;
}

export interface NbaGamesLeft { starters: number; bench: number }

export interface NbaMatchupSide {
  roster_id: string;
  name: string;
  banked: number;
  total: NbaTotal;
  games_left: NbaGamesLeft;
  slots: NbaMatchupSlot[];
  pending?: NbaOpponentPending[];
}

export interface NbaOpponentPending {
  player_id: string;
  name: string;
  slot: string;
  slot_index: number;
  score: number;
  v_next: number;
  expected_action: "LOCK" | "WAIT";
  deadline: string | null;
  reason: string;
}

export interface NbaTimelineSide { banked_mean: number; games_today: NbaGamesLeft; games_left: NbaGamesLeft }

export interface NbaTimelineRow {
  date: string | null;
  label: string;
  me: NbaTimelineSide;
  opp: NbaTimelineSide;
  p_ahead: number;
  p_win_if_ahead: number | null;
  p_win_if_behind: number | null;
  note?: string;
}

export interface NbaMatchupResponse extends NbaInjuryMeta {
  league: string;
  season: number;
  week: number;
  now: string;
  p_win: number;
  policy: string;
  me: NbaMatchupSide;
  opponent: NbaMatchupSide;
  timeline: NbaTimelineRow[];
  warnings: string[];
  freshness: NbaLockinResponse["freshness"];
}

export interface NbaWaiverDrop {
  player: NbaPlayerRef | null;
  this_week: { d_p_win: number; d_exp_points: number; use: "starts" | "bench" };
  ros_points: number;
  combined_points: number;
  keep_value: { this_week_lineup: number; ros_lineup: number };
  reason: string;
  /** Optional (backend may add): the player is on my protected list. */
  protected?: boolean;
  protected_reason?: string | null;
}

export interface NbaWaiverCandidate {
  rank: number;
  player: NbaPlayerRef & { injury_note?: string | null };
  availability: { state: "free_agent" | "waivers"; active_from: string | null; reason: string };
  trending_adds: number | null;
  games_left: number;
  games: NbaGame[];
  proj_per_game: number | null;
  ev_this_week: number | null;
  this_week: { drop: string | null; d_p_win: number; d_exp_points: number; use: "starts" | "bench" };
  ros: { weeks: { week: number; games: number; ev_slot: number; per_game: number }[]; points: number; delta_vs_best_drop: number };
  value_points: number;
  drops: NbaWaiverDrop[];
  /** Optional (backend may add): this player's claim priority / waiver position if it differs per claim. */
  claim_priority?: number | null;
}

export interface NbaWaiversResponse extends NbaInjuryMeta {
  league: string;
  season: number;
  week: number;
  now: string;
  me: { roster_id: string; name: string; waiver_position: number | string | null; claim_priority?: number | string | null };
  rules: { waiver_type: number; daily_waivers: boolean; waiver_clear_days: number; waiver_after_game_start: boolean; nightly_run: string; faab: number | null; note: string };
  baseline: { p_win: number; exp_points: number };
  considered: number;
  simulated: number;
  open_roster_spot: boolean;
  not_droppable: { player_id: string; name: string; reason: string; protected?: boolean }[];
  candidates: NbaWaiverCandidate[];
  warnings: string[];
  freshness?: Partial<NbaLockinResponse["freshness"]>;
}

// ------------------------------------------------------------------ basketball formats (best ball, H2H categories, H2H points)

export type NbaFormatId = "lockin" | "bestball" | "categories" | "points" | "roto";

export interface NbaFormat {
  format: NbaFormatId;
  label: string;
  source: string;
  verified: boolean;
  evidence: string[];
  period: "week" | "day";
  categories: string[];
  unknown_categories: string[];
  notes: string[];
  /** ESPN leagues: one lineup per matchup week or one per day. */
  lineups?: "weekly" | "daily";
  platform?: string;
  scoring_type?: string;
}

export interface NbaFormatResponse extends NbaFormat {
  key: string;
  override: { format?: string; categories?: string | string[]; period?: string };
  detected: NbaFormat;
}

export interface NbaFormatBody {
  format: "lockin" | "bestball" | "categories" | null;
  categories?: "9cat" | "8cat";
  period?: "week" | "day";
}

export interface NbaFmtEnvelope extends NbaInjuryMeta {
  league: string;
  season: number;
  week: number;
  format: NbaFormat;
  now: string;
  me: { roster_id: string; name: string };
  opponent: { roster_id: string; name: string } | null;
  warnings: string[];
  freshness: Partial<NbaLockinResponse["freshness"]>;
  assumptions?: string[];
  notes?: string[];
}

export interface NbaCatDef { key: string; label: string; short: string; kind: "count" | "pct"; stat?: string; lower: boolean }
export interface NbaCatSide { mean: number; p10: number; p90: number }
export type NbaCatState = "safe_win" | "lean_win" | "toss_up" | "lean_loss" | "safe_loss";

export interface NbaCatRow {
  key: string; label: string; short: string; kind: "count" | "pct"; lower_is_better: boolean;
  mine: NbaCatSide; opp: NbaCatSide; banked: { mine: number; opp: number };
  margin_mean: number; p_win: number; p_win_strict: number; p_tie: number; p_loss: number;
  leverage: number | null; closeness: number; state: NbaCatState; swing: boolean; swing_rank: number;
}

export interface NbaCatsMatchupResponse extends NbaFmtEnvelope {
  categories: NbaCatRow[];
  category_defs: NbaCatDef[];
  swing: string[];
  summary: {
    p_win: number; p_win_strict: number; p_tie: number; exp_cats_won: number; exp_cats_lost: number; n_categories: number;
    cats_won_distribution: number[]; games_left: { mine: number; opp: number };
  };
}

export interface NbaLineupPlayer {
  id: string; name: string; team: string | null; positions: string[]; injury: string | null; injury_info?: NbaInjuryInfo | null;
  opp?: string; tip?: string; p_play?: number | null; exp?: Record<string, number>; helps?: string[];
}
export interface NbaLineupRow { slot: string; locked: boolean; in_current_lineup: boolean; player: NbaLineupPlayer }

export interface NbaCatsLineupResponse extends NbaFmtEnvelope {
  date: string | null;
  lineup: NbaLineupRow[];
  bench: { player: NbaLineupPlayer; in_current_lineup: boolean }[];
  no_game: { id: string; name: string; slot: string | null }[];
  change?: {
    exp_cats_won: number; p_win: number; vs_default_exp_cats_won: number | null; vs_default_p_win: number | null;
    vs_current_exp_cats_won: number | null; vs_current_p_win: number | null;
  };
  now_in_sleeper?: string[];
  category_need?: Record<string, number>;
  swing?: string[];
  note?: string;
}

export interface NbaFmtWaiverPlayer extends NbaPlayerRef { injury_note?: string | null }
export interface NbaFmtAvailability { state: "free_agent" | "waivers"; active_from: string | null; reason: string | null }

export interface NbaCatsDrop {
  player: NbaFmtWaiverPlayer | null; d_exp_cats_won: number; d_p_win: number; by_category: Record<string, number>;
  keep_value: { exp_cats_won: number; p_win: number }; reason: string;
}
export interface NbaCatsCandidate {
  rank?: number;
  player: NbaFmtWaiverPlayer; availability: NbaFmtAvailability; trending_adds: number | null; games_left: number;
  games: { date: string; tip: string; opp: string }[];
  exp_per_game: Record<string, number>;
  this_week: { drop: string | null; d_exp_cats_won: number; d_p_win: number; by_category: Record<string, number> };
  value_cats: number; drops: NbaCatsDrop[];
}
export interface NbaCatsWaiversResponse extends NbaFmtEnvelope {
  category_defs: NbaCatDef[];
  baseline: { exp_cats_won: number; p_win: number };
  candidates: NbaCatsCandidate[];
  open_roster_spot: boolean; considered: number; simulated: number;
  rules: { note: string; nightly_run?: string; waiver_clear_days?: number };
}

export interface NbaBBSpread { mean: number; sd?: number; p10: number; p25?: number; p50?: number; p75?: number; p90: number }
export interface NbaBBTeamResponse extends NbaFmtEnvelope {
  period: "week" | "day";
  slots: string[];
  total: NbaBBSpread;
  by_day: { date: string; mean: number; p10: number; p90: number; players_with_games: number }[];
  players: (NbaPlayerRef & { games: number; exp_points: number; p_in_lineup: number; exp_counted: number })[];
  next_weeks: { week: number; games: number; mean: number; p10: number; p90: number }[];
  games_played: number;
  note?: string;
}

export interface NbaBBDrop {
  player: NbaFmtWaiverPlayer | null;
  this_week: { d_exp_points: number };
  ros_points: number; combined_points: number;
  keep_value: { this_week_lineup: number; ros_lineup: number };
  reason: string;
}
export interface NbaBBCandidate {
  rank?: number;
  player: NbaFmtWaiverPlayer; availability: NbaFmtAvailability; trending_adds: number | null; games_left: number;
  games: { date: string; tip: string; opp: string; proj?: NbaBBSpread }[];
  proj_per_game: number | null;
  add_alone: { this_week: number; ros: number };
  this_week: { drop: string | null; d_exp_points: number };
  ros: { points: number; delta_vs_best_drop: number; weeks: { week: number; games: number; points: number }[] };
  value_points: number;
  drops: NbaBBDrop[];
}
export interface NbaBBWaiversResponse extends NbaFmtEnvelope {
  baseline: { exp_points: number; next_weeks: number[] };
  candidates: NbaBBCandidate[];
  not_droppable?: { player_id: string; name: string; reason: string; protected?: boolean }[];
  open_roster_spot: boolean; considered: number; simulated: number;
  rules: { note: string; nightly_run?: string; waiver_clear_days?: number };
}

export interface NbaBBBoardRow {
  rank: number; id: string; name: string; team: string | null; positions: string[];
  points: number; points_this_week: number; points_next_weeks: number; games: number;
  value_over_replacement: number; round: number; rostered_by: string | null;
  injury: string | null; injury_info?: NbaInjuryInfo | null;
}
export interface NbaBBBoardResponse extends NbaFmtEnvelope {
  replacement_points: number; horizon_weeks: number; players: NbaBBBoardRow[]; note?: string;
}

export interface NbaPointsMatchupResponse extends NbaFmtEnvelope {
  summary: { p_win: number; p_tie: number; margin: NbaBBSpread; mine: NbaBBSpread; opp: NbaBBSpread };
  espn_score_now?: { mine: number; opp: number; platform?: "ESPN" | "Sleeper" } | null;
  by_day: { date: string; mine: number; opp: number; my_lineup: "espn" | "assumed"; opp_lineup: "espn" | "assumed" }[];
  my_lineups?: { date: string; mean: number; lineup_source: string; players: string[] }[];
  opp_lineups?: { date: string; mean: number; lineup_source: string; players: string[] }[];
  players: { id: string; name: string; team: string | null; positions: string[]; slot: string | null; injury: string | null; games: number; exp_points: number; starts_some_day: boolean }[];
}

export interface EspnLookupResponse {
  league_id: string; name: string; platform: "espn"; season: number; size: number; scoring_type: string;
  format: NbaFormat; lineups: "daily" | "weekly"; slots: string[];
  teams: { team_id: string; name: string; owner: string | null; wins: number; losses: number; ties: number; mine: boolean }[];
  drafted: boolean; is_active: boolean; saved: boolean;
}
