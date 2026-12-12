import { expect, type APIRequestContext } from '@playwright/test';
import type { Catalog } from '../src/api';

// Close Node fixture sockets instead of reusing idle keep-alive connections; browser traffic is unchanged.
export const fixtureHttp = { headers: { Connection: 'close' } } as const;

export async function readFixtureCatalog(request: APIRequestContext): Promise<Catalog> {
  const response = await request.get('/api/v1/instruments', fixtureHttp);
  try {
    expect(response.ok()).toBe(true);
    return await response.json() as Catalog;
  } finally {
    await response.dispose();
  }
}
