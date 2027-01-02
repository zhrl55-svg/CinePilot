export const MAX_IMAGE_BYTES = 25 * 1024 * 1024;

export function imageSizeError(file: File): string | null {
  return file.size > MAX_IMAGE_BYTES ? `「${file.name}」超过单张图片 25 MiB 上限` : null;
}
