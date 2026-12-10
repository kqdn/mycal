import { describe, expect, it } from 'vitest'
import { base64UrlToBytes } from './push'

describe('base64UrlToBytes', () => {
  it('decodes base64url without padding', () => {
    // "-_8" is base64url for 0xFB 0xFF (base64 "+/8=")
    expect(Array.from(base64UrlToBytes('-_8'))).toEqual([0xfb, 0xff])
  })

  it('decodes a padded length', () => {
    expect(Array.from(base64UrlToBytes('AQID'))).toEqual([1, 2, 3])
  })
})
