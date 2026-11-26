export type Sample = {
  id: string;
  name: string;
  category: string;
  images: number;
  model_url: string | null;
  thumbnail_url: string | null;
  size_mb: number;
};
export type Runtime = {
  ready: boolean;
  checking?: boolean;
  message: string;
  python?: string;
};
export type Job = {
  id: string;
  name: string;
  status: string;
  stage: string;
  message: string;
  iterations: number;
  iteration: number;
  images: number;
  created_at: number;
  elapsed_seconds: number;
  loss?: number;
  gaussians?: number;
  preview_url?: string;
  preview_iteration?: number;
  model_url?: string;
  initialization?: string;
};
export const terminal = (job: Job) =>
  ["completed", "failed", "cancelled", "interrupted"].includes(job.status);
export async function api<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await fetch(url, options);
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(
      typeof body.detail === "string"
        ? body.detail
        : `请求失败 (${response.status})`,
    );
  }
  return response.json();
}
