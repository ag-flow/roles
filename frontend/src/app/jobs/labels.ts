import type { Job, JobStatus, JobVideo, VideoStatus, VideoStep } from '@/lib/api/jobs';
import { PLATFORM_LABELS } from '@/lib/account-names';
import { SECRET_TYPE_LABELS } from '@/lib/api/secrets';

export const REFRESH_MS = 5000;

/** L'API n'a pas de statut « en pause » : c'est `failed` avec la raison `CANCELLED`. */
export function isPaused(work: Job | JobVideo): boolean {
  return work.status === 'failed' && work.error === 'CANCELLED';
}

const STATUS_LABELS: Record<JobStatus, string> = {
  in_progress: 'En cours',
  succeeded: 'Réussi',
  completed_with_failures: 'Terminé avec des échecs',
  failed: 'Échoué',
};

const STATUS_COLORS: Record<JobStatus, string> = {
  in_progress: '#1d4ed8',
  succeeded: '#15803d',
  completed_with_failures: '#b45309',
  failed: '#b91c1c',
};

export function describeStatus(job: Job): { label: string; color: string } {
  if (isPaused(job)) return { label: 'En pause', color: '#b45309' };
  return { label: STATUS_LABELS[job.status], color: STATUS_COLORS[job.status] };
}

/** Une couleur à part : un doublon n'est ni un échec, ni un texte obtenu ici. */
export const DUPLICATE_COLOR = '#7c3aed';

const VIDEO_COLORS: Record<VideoStatus, string> = {
  in_progress: '#6b7280',
  succeeded: '#15803d',
  failed: '#b91c1c',
  duplicate: DUPLICATE_COLOR,
};

/** En gras : la vidéo en cours de téléchargement et la suivante, à repérer dans la liste. */
export function videoStyle(video: JobVideo): { color: string; fontWeight?: number } {
  if (video.step === 'downloading') return { color: '#dc2626', fontWeight: 600 };
  if (video.is_next) return { color: '#ca8a04', fontWeight: 600 };
  return { color: isPaused(video) ? VIDEO_COLORS.in_progress : VIDEO_COLORS[video.status] };
}

const STEP_LABELS: Record<VideoStep, string> = {
  waiting: 'En attente de téléchargement',
  downloading: 'Téléchargement de l’audio',
  audio_ready: 'Audio récupéré, en attente de transcription',
  transcribing: 'Transcription en cours',
};

export function describeFailure(error: string | null): string {
  if (error === 'CANCELLED') return 'En pause';
  if (error === 'SEARCH_FAILED') return 'Recherche interrompue';
  return error ?? 'Raison inconnue';
}

/** Texte du bouton de relance, ou null s'il n'y a rien à relancer. */
export function retryLabel(job: Job): string | null {
  if (isPaused(job)) return null;
  if (job.status === 'failed') return 'Relancer';
  const { failed } = job.counts;
  if (failed === 0) return null;
  return failed > 1 ? `Relancer les ${failed} vidéos en échec` : 'Relancer la vidéo en échec';
}

/** Une vidéo en pause, ou laissée par une recherche ratée, se relance avec tout son travail. */
export function canRetryVideo(job: Job, video: JobVideo): boolean {
  // Un doublon s'annule même en pause : la vidéo attend alors la reprise.
  if (video.status === 'duplicate') return job.status !== 'failed' || isPaused(job);
  return video.status === 'failed' && !isPaused(job) && !['CANCELLED', 'SEARCH_FAILED'].includes(video.error ?? '');
}

/** Le rythme n'a de sens que sur une chaîne dont il reste des vidéos à prendre. */
export function hasPace(job: Job): boolean {
  return job.counts.total > 1 && job.status !== 'succeeded' && !isPaused(job);
}

export function describeVideo(video: JobVideo): string {
  if (video.status === 'succeeded') {
    const service = video.transcribed_by;
    if (!service) return 'Transcription prête';
    const labels: Record<string, string> = SECRET_TYPE_LABELS;
    return `Transcrite par ${labels[service] ?? service}`;
  }
  if (video.status === 'duplicate') return describeDuplicate(video);
  if (video.status === 'failed') return describeFailure(video.error);
  return STEP_LABELS[video.step ?? 'waiting'];
}

function describeDuplicate({ original }: JobVideo): string {
  if (!original) return 'Même vidéo déjà prise sur un autre réseau, purgée depuis';
  const state = original.transcribed ? 'déjà transcrite' : 'prise';
  return `Même vidéo ${state} sur ${platformLabel(original.platform)}`;
}

export function platformLabel(platform: string): string {
  // « Fichier vidéo » ici et non avec les réseaux : on n'y enregistre pas de compte.
  const labels: Record<string, string> = { ...PLATFORM_LABELS, web: 'Fichier vidéo' };
  return labels[platform] ?? platform;
}

const plural = (n: number, one: string, many: string) => `${n} ${n > 1 ? many : one}`;

export function summarize(job: Job): string {
  if (job.status === 'failed' && !isPaused(job)) return describeFailure(job.error);
  const { total, audio_ready, succeeded, failed, duplicates } = job.counts;
  if (total === 0) return job.status === 'in_progress' ? 'Recherche des vidéos…' : 'Aucune vidéo';
  if (job.searching) return `${plural(total, 'vidéo trouvée', 'vidéos trouvées')}, recherche en cours…`;
  return [
    plural(total, 'vidéo', 'vidéos'),
    audio_ready > 0 && plural(audio_ready, 'audio récupéré', 'audios récupérés'),
    succeeded > 0 && plural(succeeded, 'transcrite', 'transcrites'),
    duplicates > 0 && plural(duplicates, 'doublon', 'doublons'),
    failed > 0 && plural(failed, 'échec', 'échecs'),
  ]
    .filter(Boolean)
    .join(' · ');
}

const FOREVER = 'C’est définitif : il faudrait repayer pour les transcrire de nouveau.';

export function purgeWarning(job: Job): string {
  const { total, succeeded } = job.counts;
  return `Purger ${job.title ?? job.url} ? ${contents(total, succeeded)} ${FOREVER}`;
}

export function purgeAllWarning(jobs: Job[]): string {
  const sum = (count: 'total' | 'succeeded') => jobs.reduce((n, job) => n + job.counts[count], 0);
  const title = `Purger ${plural(jobs.length, 'travail réussi', 'travaux réussis')} ?`;
  return `${title} ${contents(sum('total'), sum('succeeded'))} ${FOREVER}`;
}

export const keptMessage = (jobs: number, reason: string) =>
  `${plural(jobs, 'travail n’a pas pu être purgé', 'travaux n’ont pas pu être purgés')}. ${reason}`;

const contents = (videos: number, texts: number) =>
  `Seront supprimés : ${plural(videos, 'vidéo', 'vidéos')} et ${plural(texts, 'texte', 'textes')}.`;
