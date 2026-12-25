import type { RateLimit } from '@/lib/types';
import { api } from './client';

export type JobStatus = 'in_progress' | 'succeeded' | 'completed_with_failures' | 'failed';
export type VideoStatus = 'in_progress' | 'succeeded' | 'failed' | 'duplicate';
export type VideoStep = 'waiting' | 'downloading' | 'audio_ready' | 'transcribing';

export interface Job extends RateLimit {
  id: string;
  url: string;
  platform: string;
  title: string | null;
  status: JobStatus;
  /** La recherche des vidéos dure encore : leur liste s'allonge. */
  searching: boolean;
  error: string | null;
  counts: { total: number; audio_ready: number; succeeded: number; failed: number; duplicates: number };
  /** Au plus tôt, selon le rythme ; null si rien n'attend ou si tout est suspendu. */
  next_download_at: string | null;
  /** Une chaîne plus ancienne de la même plateforme passe avant. */
  waiting_for_previous: boolean;
  created_at: string;
}

/** Vidéo gardée à la place d'un doublon, sur un autre réseau. */
export interface OriginalVideo {
  id: string;
  platform: string;
  url: string;
  transcribed: boolean;
}

export interface JobVideo {
  id: string;
  url: string | null;
  title: string | null;
  duration_s: number | null;
  status: VideoStatus;
  step: VideoStep | null;
  error: string | null;
  /** Service qui a produit le texte ; null tant que la vidéo n'est pas transcrite. */
  transcribed_by: string | null;
  /** Compte qui a téléchargé la vidéo ; null avant, sans compte, ou s'il a été révoqué. */
  account_id: string | null;
  /** Prochaine vidéo du travail à être téléchargée. */
  is_next: boolean;
  /** Pour un doublon ; null si le travail de l'original a été purgé. */
  original: OriginalVideo | null;
}

export interface JobDetail extends Job {
  videos: JobVideo[];
}

export interface VideoResult {
  status: VideoStatus;
  result: { segments: { text: string }[]; model?: string } | null;
  expires_at: string | null;
}

export async function getResult(videoId: string): Promise<VideoResult> {
  return api<VideoResult>(`/api/results/${videoId}`);
}

export async function listJobs(): Promise<Job[]> {
  return api<Job[]>('/api/jobs');
}

export async function getJob(id: string): Promise<JobDetail> {
  return api<JobDetail>(`/api/jobs/${id}`);
}

export async function submitJob(url: string): Promise<Job> {
  return api<Job>('/api/jobs', { method: 'POST', body: JSON.stringify({ url }) });
}

export async function retryJob(id: string): Promise<Job> {
  return api<Job>(`/api/jobs/${id}/retry`, { method: 'POST' });
}

export async function retryVideo(jobId: string, videoId: string): Promise<Job> {
  return api<Job>(`/api/jobs/${jobId}/videos/${videoId}/retry`, { method: 'POST' });
}

export async function setPace(id: string, limit: RateLimit): Promise<Job> {
  return api<Job>(`/api/jobs/${id}`, { method: 'PATCH', body: JSON.stringify(limit) });
}

export async function resumeJob(id: string): Promise<Job> {
  return api<Job>(`/api/jobs/${id}/resume`, { method: 'POST' });
}

export async function cancelJob(id: string): Promise<Job> {
  return api<Job>(`/api/jobs/${id}/cancel`, { method: 'POST' });
}

export async function purgeJob(id: string): Promise<void> {
  return api<void>(`/api/jobs/${id}`, { method: 'DELETE' });
}
