import type { GeocodeResult } from '../types/site';

interface NominatimItem {
  display_name: string;
  lat: string;
  lon: string;
}

export async function searchLocation(query: string): Promise<GeocodeResult[]> {
  const trimmed = query.trim();
  if (!trimmed) return [];

  const url = `https://nominatim.openstreetmap.org/search?format=json&limit=5&q=${encodeURIComponent(
    trimmed
  )}`;

  const res = await fetch(url, {
    headers: {
      Accept: 'application/json',
    },
  });

  if (!res.ok) {
    throw new Error(`지오코딩 요청 실패 (${res.status})`);
  }

  const data = (await res.json()) as NominatimItem[];
  return data.map((item) => ({
    displayName: item.display_name,
    lat: parseFloat(item.lat),
    lng: parseFloat(item.lon),
  }));
}
