import L from 'leaflet';

// Ensure global L is attached before leaflet-draw UMD script executes
(window as unknown as { L: typeof L }).L = L;

export default L;
