// Compatibility cleanup for pages cached before automatic WGC became standard.
// This script deliberately creates no setting and makes no preference request.
document.querySelectorAll('.capture-backend-settings').forEach(node => node.remove());
