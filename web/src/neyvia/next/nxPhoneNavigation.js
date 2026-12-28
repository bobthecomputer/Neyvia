export const PHONE_DESTINATIONS = ['home', 'chats', 'agents', 'more'];
export function phoneDestination(route) {
  return PHONE_DESTINATIONS.includes(route.view) ? route.view : 'home';
}
export function phoneRoute(destination) {
  return { chat: '', view: destination === 'home' ? '' : destination };
}
export function canSwipeBack(start, end) {
  return Boolean(start && end && start.x >= 0 && start.x <= 24 && end.x - start.x >= 80 && Math.abs(end.y - start.y) < 48);
}
export function swipeBackDistance(start, point, width) {
  if (!start || !point || start.x < 0 || start.x > 24 || Math.abs(point.y - start.y) >= 48) return 0;
  return Math.max(0, Math.min(width, point.x - start.x));
}
