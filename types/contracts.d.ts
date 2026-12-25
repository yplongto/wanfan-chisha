// Shared zero-runtime-byte TypeScript contract definitions between FastAPI backend and Mini Program.

declare global {
  const wx: any;
  function getApp(): any;
  function Page(options: any): void;
  function App(options: any): void;
}

export type PhotoSubjectSource = 'dish' | 'semantic' | 'package' | 'openai_vision';
export type PhotoSubjectKind = '食物' | '生活用品' | '宠物' | '其他';
export type FridgeScope = 'auto' | 'local' | 'personal_cloud' | 'room';
export type AgentActionType = 'add_dishes' | 'replace_planned_dishes' | 'update_fridge' | 'save_recipes';

export interface PhotoIngredient {
  name: string;
  amount: number | null;
  unit: string;
  confidence?: number;
  kind?: '食材' | '生活用品';
}

export interface PhotoSubject {
  name: string;
  kind: PhotoSubjectKind;
  source: PhotoSubjectSource;
  tentative?: boolean;
  items?: string[];
  alternatives?: string[];
  tip?: string;
}

export interface PhotoAnalysis {
  engine?: string;
  ingredients?: PhotoIngredient[];
  subject?: PhotoSubject;
  single_subject?: boolean;
  tip?: string;
}

export interface AgentActionCard {
  id: string;
  type: AgentActionType;
  title: string;
  summary: string;
  payload: Record<string, any>;
}

export interface AgentApplyActionRequest {
  action_id?: string;
  type: AgentActionType;
  payload: Record<string, any>;
  room_code?: string;
  fridge_scope?: FridgeScope;
}
