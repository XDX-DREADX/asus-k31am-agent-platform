import React, { useState } from 'react';
import { driveApi } from '../api';
import { formatBytes } from '../tauriBridge';
import type { DriveItem } from '../types';

interface PhotosMemoriesViewProps {
  mediaItems: DriveItem[];
  onPreviewItem: (item: DriveItem) => void;
}

const ALBUMS = ['All Memories', 'Bali 2026', 'Yogyakarta', 'Family Dinners'];

export const PhotosMemoriesView: React.FC<PhotosMemoriesViewProps> = ({
  mediaItems,
  onPreviewItem,
}) => {
  const [selectedAlbum, setSelectedAlbum] = useState('All Memories');

  const filtered =
    selectedAlbum === 'All Memories'
      ? mediaItems
      : mediaItems.filter((i) => (i.album_name || 'Bali 2026') === selectedAlbum);

  const featured = filtered[0] || mediaItems[0];
  const totalBytes = filtered.reduce((acc, i) => acc + i.size_bytes, 0);

  return (
    <div className="space-y-6">
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
        <div>
          <h1 className="font-headline text-2xl font-bold text-light-on-surface dark:text-dark-on-surface">
            Family Photos &amp; Memories
          </h1>
          <p className="text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant mt-0.5">
            Galeri keluarga terindeks lokal dengan checksum SHA-256
          </p>
        </div>
        <div className="flex items-center flex-wrap gap-1.5">
          {ALBUMS.map((album) => {
            const active = selectedAlbum === album;
            return (
              <button
                key={album}
                type="button"
                onClick={() => setSelectedAlbum(album)}
                className={`px-3 py-1.5 rounded-full text-xs font-semibold transition-colors ${
                  active
                    ? 'bg-light-primary dark:bg-dark-primary text-light-on-primary dark:text-dark-on-primary'
                    : 'glass-panel text-light-on-surface-variant dark:text-dark-on-surface-variant'
                }`}
              >
                {album}
              </button>
            );
          })}
        </div>
      </div>

      {/* Featured Memory Hero Card */}
      {featured && (
        <section className="relative rounded-2xl overflow-hidden h-56 shadow-md glass-panel">
          {featured.item_type === 'photo' ? (
            <img
              src={driveApi.getContentUrl(featured.item_id)}
              alt={featured.name}
              className="w-full h-full object-cover"
            />
          ) : (
            <div className="w-full h-full bg-gradient-to-br from-blue-600 to-indigo-700" />
          )}
          <div className="absolute inset-0 bg-gradient-to-t from-dark-background/85 via-dark-background/35 to-transparent" />
          <div className="absolute bottom-0 left-0 right-0 p-5 flex flex-col sm:flex-row sm:items-end justify-between gap-3">
            <div>
              <span className="font-mono text-[11px] uppercase text-blue-200">
                Featured Memory · {featured.album_name || 'Family'}
              </span>
              <h2 className="font-headline text-xl font-bold text-white">{featured.name}</h2>
              <p className="text-xs text-slate-200">
                Backed up on ASUS K31AM-J · SHA-256 Verified
              </p>
            </div>
            <button
              type="button"
              onClick={() => onPreviewItem(featured)}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-full bg-white/90 text-slate-900 text-xs font-semibold hover:bg-white shrink-0"
            >
              <span className="material-symbols-outlined text-[18px]">play_circle</span>
              <span>Open Slideshow</span>
            </button>
          </div>
        </section>
      )}

      {/* Timeline Media Grid */}
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="font-headline text-base font-bold">
            {selectedAlbum} · Timeline
          </h2>
          <span className="font-mono text-xs text-light-on-surface-variant dark:text-dark-on-surface-variant">
            {filtered.length} Items · {formatBytes(totalBytes)}
          </span>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          {filtered.map((item) => (
            <button
              key={item.item_id}
              type="button"
              onClick={() => onPreviewItem(item)}
              className="glass-panel rounded-xl overflow-hidden flex flex-col text-left hover:scale-[1.01] transition-transform"
            >
              <div className="relative w-full h-40 bg-light-surface-container-high dark:bg-dark-surface-container-high">
                {item.item_type === 'photo' ? (
                  <img
                    src={driveApi.getContentUrl(item.item_id)}
                    alt={item.name}
                    className="w-full h-full object-cover"
                  />
                ) : (
                  <div className="w-full h-full flex items-center justify-center bg-slate-900/80 text-white">
                    <span className="material-symbols-outlined icon-filled text-[40px]">
                      play_circle
                    </span>
                  </div>
                )}
              </div>
              <div className="p-3 flex items-center justify-between gap-2 w-full">
                <span className="text-sm font-semibold truncate">{item.name}</span>
                <span className="font-mono text-[11px] px-1.5 py-0.5 rounded bg-light-surface-container-low dark:bg-dark-surface-container-high shrink-0">
                  {item.media_badge || (item.item_type === 'video' ? '4K' : 'RAW')}
                </span>
              </div>
            </button>
          ))}
        </div>
      </section>
    </div>
  );
};
