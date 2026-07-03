import jwt, { SignOptions } from 'jsonwebtoken';
import { Types } from 'mongoose';
import { UserRole } from '../types';

interface TokenPayload {
  userId: string;
  role: UserRole;
}

// Fail fast: never sign or verify tokens with a hardcoded fallback secret,
// which would let anyone forge valid tokens if the env var is unset.
const requireSecret = (name: 'JWT_SECRET' | 'JWT_REFRESH_SECRET'): string => {
  const value = process.env[name];
  if (!value) {
    throw new Error(`${name} environment variable is required`);
  }
  return value;
};

export const generateAccessToken = (userId: Types.ObjectId, role: UserRole): string => {
  const opts: SignOptions = { expiresIn: (process.env.JWT_EXPIRES_IN || '15m') as SignOptions['expiresIn'] };
  return jwt.sign({ userId: userId.toString(), role }, requireSecret('JWT_SECRET'), opts);
};

export const generateRefreshToken = (userId: Types.ObjectId, role: UserRole): string => {
  const opts: SignOptions = { expiresIn: (process.env.JWT_REFRESH_EXPIRES_IN || '7d') as SignOptions['expiresIn'] };
  return jwt.sign({ userId: userId.toString(), role }, requireSecret('JWT_REFRESH_SECRET'), opts);
};

export const verifyAccessToken = (token: string): TokenPayload =>
  jwt.verify(token, requireSecret('JWT_SECRET')) as TokenPayload;

export const verifyRefreshToken = (token: string): TokenPayload =>
  jwt.verify(token, requireSecret('JWT_REFRESH_SECRET')) as TokenPayload;
