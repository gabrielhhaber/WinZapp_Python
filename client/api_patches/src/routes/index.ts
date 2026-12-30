/*
 * Copyright 2021 WPPConnect Team
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
import { Router } from 'express';
import multer from 'multer';
import swaggerUi from 'swagger-ui-express';

import uploadConfig from '../config/upload';
import * as CallController from '../controller/callController';
import * as CatalogController from '../controller/catalogController';
import * as ChatListsController from '../controller/chatListsController';
import * as CommunityController from '../controller/communityController';
import ContactController from '../controller/contactController';
import * as ContactSaveController from '../controller/contactSaveController';
import * as DeviceController from '../controller/deviceController';
import { encryptSession } from '../controller/encryptController';
import * as GroupController from '../controller/groupController';
import * as GroupOperationsController from '../controller/groupOperationsController';
import * as LabelsController from '../controller/labelsController';
import * as MessageController from '../controller/messageController';
import * as PinnedMessagesController from '../controller/pinnedMessagesController';
import * as StickersController from '../controller/stickersController';
import * as PrivacyController from '../controller/privacyController';
import * as PollController from '../controller/pollController';
import * as EventController from '../controller/eventController';
import * as ScheduleController from '../controller/scheduleController';
import * as CommunityCommentsController from '../controller/communityCommentsController';
import * as CommunityOverviewController from '../controller/communityOverviewController';
import * as ChannelsPanelController from '../controller/channelsPanelController';
import * as CommunityJoinController from '../controller/communityJoinController';
import * as PageHeapController from '../controller/pageHeapController';
import * as StatusDeleteController from '../controller/statusDeleteController';
import * as StatusViewersController from '../controller/statusViewersController';
import * as StatusSeenController from '../controller/statusSeenController';
import * as CommunityAdminController from '../controller/communityAdminController';
import * as CommerceController from '../controller/commerceController';
import * as ContactDetailsController from '../controller/contactDetailsController';
import * as MemberTagsController from '../controller/memberTagsController';
import * as ContactSafetyController from '../controller/contactSafetyController';
import * as OrderConfirmController from '../controller/orderConfirmController';
import * as ButtonReplyController from '../controller/buttonReplyController';
import * as GroupMembershipRequestsController from '../controller/groupMembershipRequestsController';
import * as MiscController from '../controller/miscController';
import * as NewsletterController from '../controller/newsletterController';
import * as OrderController from '../controller/orderController';
import * as SessionController from '../controller/sessionController';
import * as StatusController from '../controller/statusController';
import verifyToken from '../middleware/auth';
import * as HealthCheck from '../middleware/healthCheck';
import * as prometheusRegister from '../middleware/instrumentation';
import statusConnection from '../middleware/statusConnection';
import swaggerDocument from '../swagger.json';

const upload = multer(uploadConfig as any) as any;
const routes: Router = Router();

routes.get('/api/:session/custom-lists', verifyToken, statusConnection, ChatListsController.readLists);
routes.post('/api/:session/custom-lists', verifyToken, statusConnection, ChatListsController.changeList);

// ── WinZapp multi-account: Node instance identity (plan Zad 3.0) ─────────────
// Public, unauthenticated, read-only. Lets a WinZapp client verify that THIS
// specific Node instance (not just "something on the port") is the one it
// started/expects, and recover its pid. installation_id / instance_id are
// injected via env by the client that spawned this server (main.py). Used by
// client/node_coord.identity_matches() + startup recovery.
routes.get('/winzapp/identity', (_req, res) => {
  res.json({
    installation_id: process.env.WINZAPP_INSTALLATION_ID || '',
    instance_id: process.env.WINZAPP_INSTANCE_ID || '',
    protocol_version: 1,
    pid: process.pid,
  });
});

// Generate Token
routes.post('/api/:session/:secretkey/generate-token', encryptSession);

// All Sessions
routes.get('/api/:secretkey/show-all-sessions', (_req, res) =>
  res.status(410).json({
    message: 'Use POST /api/show-all-sessions with the x-secret-key header.',
  })
);
routes.post('/api/show-all-sessions', SessionController.showAllSessions);
routes.post('/api/:secretkey/start-all', SessionController.startAllSessions);

// Sessions
routes.get(
  '/api/:session/check-connection-session',
  verifyToken,
  SessionController.checkConnectionSession
);
routes.post(
  '/api/:session/reconnect-socket-stream',
  verifyToken,
  SessionController.reconnectSocketStream
);
routes.get(
  '/api/:session/get-media-by-message/:messageId',
  verifyToken,
  SessionController.getMediaByMessage
);
routes.post(
  '/api/:session/get-media-by-message/:messageId',
  verifyToken,
  SessionController.getMediaByMessage
);
routes.get(
  '/api/:session/get-platform-from-message/:messageId',
  verifyToken,
  DeviceController.getPlatformFromMessage
);
routes.get(
  '/api/:session/qrcode-session',
  verifyToken,
  SessionController.getQrCode
);
routes.post(
  '/api/:session/start-session',
  verifyToken,
  SessionController.startSession
);
routes.post(
  '/api/:session/logout-session',
  verifyToken,
  SessionController.logOutSession
);
routes.post(
  '/api/:session/:secretkey/clear-session-data',
  MiscController.clearSessionData
);
routes.post(
  '/api/:session/close-session',
  verifyToken,
  SessionController.closeSession
);
// Deliberately WITHOUT statusConnection, unlike every other phone-carrying
// route in this file: WinZapp posts {phone, isGroup, isLid} here (main.py's
// subscribe_presence), so the middleware's contact-validation pass is not a
// no-op. For a plain 1:1 phone JID (isGroup/isLid false, not ending @lid) it
// reaches `checkNumberStatus(contact)`, whose result is `.catch()`ed to
// undefined — so any contact WhatsApp's directory fails to resolve, *or that
// merely errors*, is answered with a 400 "O número X não existe." and the
// controller never runs. That silently kills typing/online indicators for
// that chat, and costs an extra page round-trip on every conversation open.
// The 500 problem described below does not apply here either: this route is
// called when a conversation is opened, not by a timer, so it never produced
// the endless train of errors the middleware was added to stop.
routes.post(
  '/api/:session/subscribe-presence',
  verifyToken,
  SessionController.subscribePresence
);
// statusConnection here: the controller calls `req.client.setOnlinePresence()`
// unconditionally, and req.client is undefined whenever there is no live
// session — so without the middleware the call throws a TypeError that the
// controller's blanket catch reports as an HTTP 500. That is how a perfectly
// ordinary "not paired yet" turned into a server error: WinZapp's presence
// keep-alive fires every 20 s while the window has focus, so an unpaired or
// dropped session produced an endless train of 500s that said nothing about
// the actual cause. statusConnection answers the same 404 {status:
// 'Disconnected'} the rest of the API uses.
//
// Safe for this route specifically: the middleware's contact-validation pass
// reads req.body.phone, and this route sends none, so contactToArray()
// returns an empty list and the loop is a no-op. Only the connection probe
// applies.
routes.post(
  '/api/:session/set-online-presence',
  verifyToken,
  statusConnection,
  SessionController.setOnlinePresence
);
routes.post(
  '/api/:session/download-media',
  verifyToken,
  statusConnection,
  SessionController.downloadMediaByMessage
);

// Messages
routes.post(
  '/api/:session/send-message',
  verifyToken,
  statusConnection,
  MessageController.sendMessage
);
routes.post(
  '/api/:session/edit-message',
  verifyToken,
  statusConnection,
  MessageController.editMessage
);
routes.post(
  '/api/:session/pin-message',
  verifyToken,
  statusConnection,
  MessageController.pinMessage
);
routes.get(
  '/api/:session/message-comments/:messageId',
  verifyToken,
  statusConnection,
  CommunityCommentsController.getComments
);
routes.post(
  '/api/:session/message-comments/:messageId',
  verifyToken,
  statusConnection,
  CommunityCommentsController.sendCommentMessage
);
routes.post(
  '/api/:session/pinned-messages',
  verifyToken,
  statusConnection,
  PinnedMessagesController.readPinnedMessages
);
// WinZapp: favourite and recent stickers, and sending a sticker already on
// WhatsApp's servers, sound included (stickersController.ts).
routes.get('/api/:session/stickers/favorites', verifyToken, statusConnection,
  StickersController.listFavoriteStickers);
routes.get('/api/:session/stickers/recent', verifyToken, statusConnection,
  StickersController.listRecentStickers);
routes.post('/api/:session/stickers/send', verifyToken, statusConnection,
  StickersController.sendStickerRoute);
routes.post('/api/:session/stickers/favorite', verifyToken, statusConnection,
  StickersController.setStickerFavorite);
routes.post('/api/:session/stickers/favorite-state', verifyToken, statusConnection,
  StickersController.stickerFavoriteState);
routes.post('/api/:session/stickers/recent/remove', verifyToken, statusConnection,
  StickersController.removeRecentSticker);
routes.post(
  '/api/:session/poll-votes',
  verifyToken,
  statusConnection,
  PollController.readPollVotesRoute
);
routes.post(
  '/api/:session/poll-voters',
  verifyToken,
  statusConnection,
  PollController.readPollVotersRoute
);
routes.post(
  '/api/:session/vote-poll',
  verifyToken,
  statusConnection,
  PollController.votePollRoute
);
routes.post(
  '/api/:session/event-responses',
  verifyToken,
  statusConnection,
  EventController.readEventResponsesRoute
);
routes.post(
  '/api/:session/event-respond',
  verifyToken,
  statusConnection,
  EventController.respondEventRoute
);
routes.post(
  '/api/:session/send-event',
  verifyToken,
  statusConnection,
  EventController.sendEventRoute
);
routes.post(
  '/api/:session/edit-event',
  verifyToken,
  statusConnection,
  EventController.editEventRoute
);
routes.post(
  '/api/:session/schedule-message',
  verifyToken,
  statusConnection,
  ScheduleController.scheduleMessageRoute
);
routes.post(
  '/api/:session/scheduled-messages',
  verifyToken,
  statusConnection,
  ScheduleController.listScheduledRoute
);
routes.post(
  '/api/:session/unschedule-message',
  verifyToken,
  statusConnection,
  ScheduleController.unscheduleRoute
);
routes.post(
  '/api/:session/mark-played',
  verifyToken,
  statusConnection,
  MessageController.markPlayed
);
routes.post(
  '/api/:session/send-image',
  upload.single('file'),
  verifyToken,
  statusConnection,
  MessageController.sendFile
);
routes.post(
  '/api/:session/send-sticker',
  upload.single('file'),
  verifyToken,
  statusConnection,
  MessageController.sendImageAsSticker
);
routes.post(
  '/api/:session/send-sticker-gif',
  upload.single('file'),
  verifyToken,
  statusConnection,
  MessageController.sendImageAsStickerGif
);
routes.post(
  '/api/:session/send-reply',
  verifyToken,
  statusConnection,
  MessageController.replyMessage
);
routes.post(
  '/api/:session/send-file',
  upload.single('file'),
  verifyToken,
  statusConnection,
  MessageController.sendFile
);
routes.post(
  '/api/:session/send-file-base64',
  verifyToken,
  statusConnection,
  MessageController.sendFile
);
routes.post(
  '/api/:session/send-voice',
  verifyToken,
  statusConnection,
  MessageController.sendVoice
);
routes.post(
  '/api/:session/send-voice-base64',
  verifyToken,
  statusConnection,
  MessageController.sendVoice64
);
routes.get(
  '/api/:session/status-session',
  verifyToken,
  SessionController.getSessionState
);
// A full V8 garbage collection of the WhatsApp Web page, asked for after a
// large sync batch (issue #379; pageHeapController.ts). No connection probe:
// it needs only the page, and the probe would be one more evaluation in it.
routes.post(
  '/api/:session/collect-page-garbage',
  verifyToken,
  PageHeapController.collectGarbage
);
routes.post(
  '/api/:session/send-status',
  verifyToken,
  statusConnection,
  MessageController.sendStatusText
);
routes.post(
  '/api/:session/send-status-voice-base64',
  verifyToken,
  statusConnection,
  MessageController.sendStatusVoice64
);
routes.post(
  '/api/:session/send-link-preview',
  verifyToken,
  statusConnection,
  MessageController.sendLinkPreview
);
routes.post(
  '/api/:session/send-location',
  verifyToken,
  statusConnection,
  MessageController.sendLocation
);
routes.post(
  '/api/:session/send-mentioned',
  verifyToken,
  statusConnection,
  MessageController.sendMentioned
);
routes.post(
  '/api/:session/send-buttons',
  verifyToken,
  statusConnection,
  MessageController.sendButtons
);
routes.post(
  '/api/:session/send-carousel',
  verifyToken,
  statusConnection,
  MessageController.sendCarousel
);
routes.post(
  '/api/:session/send-list-message',
  verifyToken,
  statusConnection,
  MessageController.sendListMessage
);
routes.post(
  '/api/:session/send-order-message',
  verifyToken,
  statusConnection,
  MessageController.sendOrderMessage
);
routes.post(
  '/api/:session/send-poll-message',
  verifyToken,
  statusConnection,
  MessageController.sendPollMessage
);
routes.post(
  '/api/:session/send-pix-key',
  verifyToken,
  statusConnection,
  MessageController.sendPixMessage
);

// Group
routes.get('/api/:session/group-invitation/:groupId', verifyToken, statusConnection,
  GroupOperationsController.readInvitation);
routes.post('/api/:session/group-invitation/:groupId/reset', verifyToken, statusConnection,
  GroupOperationsController.resetInvitation);
// Pending requests to join a group and the admin's answer (WinZapp's own:
// wppconnect-server has no route for the library's functions).
routes.get('/api/:session/group-membership-requests/:groupId', verifyToken, statusConnection,
  GroupMembershipRequestsController.listRequests);
routes.post('/api/:session/group-membership-requests/:groupId/approve', verifyToken, statusConnection,
  GroupMembershipRequestsController.approveRequests);
routes.post('/api/:session/group-membership-requests/:groupId/reject', verifyToken, statusConnection,
  GroupMembershipRequestsController.rejectRequests);
routes.get(
  '/api/:session/all-broadcast-list',
  verifyToken,
  statusConnection,
  GroupController.getAllBroadcastList
);
routes.get(
  '/api/:session/all-groups',
  verifyToken,
  statusConnection,
  GroupController.getAllGroups
);
routes.get(
  '/api/:session/group-members/:groupId',
  verifyToken,
  statusConnection,
  GroupController.getGroupMembers
);
routes.get(
  '/api/:session/common-groups/:wid',
  verifyToken,
  statusConnection,
  GroupController.getCommonGroups
);
routes.get(
  '/api/:session/group-admins/:groupId',
  verifyToken,
  statusConnection,
  GroupController.getGroupAdmins
);
routes.get(
  '/api/:session/group-info/:groupId',
  verifyToken,
  statusConnection,
  GroupOperationsController.getGroupInfo
);
routes.get(
  '/api/:session/group-invite-link/:groupId',
  verifyToken,
  statusConnection,
  GroupController.getGroupInviteLink
);
routes.get(
  '/api/:session/group-revoke-link/:groupId',
  verifyToken,
  statusConnection,
  GroupController.revokeGroupInviteLink
);
routes.get(
  '/api/:session/group-members-ids/:groupId',
  verifyToken,
  statusConnection,
  GroupController.getGroupMembersIds
);
routes.post(
  '/api/:session/create-group',
  verifyToken,
  statusConnection,
  GroupController.createGroup
);
routes.post(
  '/api/:session/leave-group',
  verifyToken,
  statusConnection,
  GroupController.leaveGroup
);
routes.post(
  '/api/:session/join-code',
  verifyToken,
  statusConnection,
  GroupOperationsController.joinGroupByCode
);
routes.post(
  '/api/:session/add-participant-group',
  verifyToken,
  statusConnection,
  GroupController.addParticipant
);
routes.post(
  '/api/:session/remove-participant-group',
  verifyToken,
  statusConnection,
  GroupController.removeParticipant
);
routes.post(
  '/api/:session/promote-participant-group',
  verifyToken,
  statusConnection,
  GroupController.promoteParticipant
);
routes.post(
  '/api/:session/demote-participant-group',
  verifyToken,
  statusConnection,
  GroupController.demoteParticipant
);
routes.post(
  '/api/:session/group-info-from-invite-link',
  verifyToken,
  statusConnection,
  GroupOperationsController.getGroupInfoFromInviteLink
);
routes.post(
  '/api/:session/group-description',
  verifyToken,
  statusConnection,
  GroupController.setGroupDescription
);
routes.post(
  '/api/:session/group-property',
  verifyToken,
  statusConnection,
  GroupController.setGroupProperty
);
routes.post(
  '/api/:session/group-subject',
  verifyToken,
  statusConnection,
  GroupController.setGroupSubject
);
routes.post(
  '/api/:session/messages-admins-only',
  verifyToken,
  statusConnection,
  GroupController.setMessagesAdminsOnly
);
routes.post(
  '/api/:session/group-pic',
  upload.single('file'),
  verifyToken,
  statusConnection,
  GroupController.setGroupProfilePic
);
routes.post(
  '/api/:session/change-privacy-group',
  verifyToken,
  statusConnection,
  GroupController.changePrivacyGroup
);

// Chat
routes.get(
  '/api/:session/all-chats',
  verifyToken,
  statusConnection,
  DeviceController.getAllChats
);
routes.post(
  '/api/:session/list-chats',
  verifyToken,
  statusConnection,
  DeviceController.listChats
);

routes.get(
  '/api/:session/all-chats-archived',
  verifyToken,
  statusConnection,
  DeviceController.getAllChatsArchiveds
);
routes.get(
  '/api/:session/all-chats-with-messages',
  verifyToken,
  statusConnection,
  DeviceController.getAllChatsWithMessages
);
routes.get(
  '/api/:session/all-messages-in-chat/:phone',
  verifyToken,
  statusConnection,
  DeviceController.getAllMessagesInChat
);
routes.get(
  '/api/:session/all-new-messages',
  verifyToken,
  statusConnection,
  DeviceController.getAllNewMessages
);
routes.get(
  '/api/:session/unread-messages',
  verifyToken,
  statusConnection,
  DeviceController.getUnreadMessages
);
routes.get(
  '/api/:session/all-unread-messages',
  verifyToken,
  statusConnection,
  DeviceController.getAllUnreadMessages
);
routes.get(
  '/api/:session/chat-by-id/:phone',
  verifyToken,
  statusConnection,
  DeviceController.getChatById
);
routes.get(
  '/api/:session/message-by-id/:messageId',
  verifyToken,
  statusConnection,
  DeviceController.getMessageById
);
routes.get(
  '/api/:session/chat-is-online/:phone',
  verifyToken,
  statusConnection,
  DeviceController.getChatIsOnline
);
routes.get(
  '/api/:session/last-seen/:phone',
  verifyToken,
  statusConnection,
  DeviceController.getLastSeen
);
routes.get(
  '/api/:session/list-mutes/:type',
  verifyToken,
  statusConnection,
  DeviceController.getListMutes
);
routes.get(
  '/api/:session/load-messages-in-chat/:phone',
  verifyToken,
  statusConnection,
  DeviceController.loadAndGetAllMessagesInChat
);
routes.get(
  '/api/:session/get-messages/:phone',
  verifyToken,
  statusConnection,
  DeviceController.getMessages
);
// Asks the phone for history older than what this device holds — the REST
// equivalent of WhatsApp Web's "get older messages from your phone" banner.
// POST because it sends a request out to the primary device.
routes.post(
  '/api/:session/request-older-messages/:phone',
  verifyToken,
  statusConnection,
  DeviceController.requestOlderMessages
);
// Read-only: the same verdicts, with nothing sent to the phone.
routes.get(
  '/api/:session/older-history-state/:phone',
  verifyToken,
  statusConnection,
  DeviceController.olderHistoryState
);
// Asks the phone for the chats past the 399 its first batch is capped at
// (WhatsApp Web's own RECENT_CONVERSATIONS_ON_DEMAND request).
routes.post(
  '/api/:session/request-recent-conversations',
  verifyToken,
  statusConnection,
  DeviceController.requestRecentConversations
);
// Read-only diagnostic: is WhatsApp Web's history-sync pipeline alive at all?
routes.get(
  '/api/:session/history-sync-status',
  verifyToken,
  statusConnection,
  DeviceController.getHistorySyncStatus
);
// Frees a history-sync queue stuck behind an on-demand chunk that can never be
// processed, and restarts the processing loop. No-op on a healthy queue.
routes.post(
  '/api/:session/unblock-history-sync',
  verifyToken,
  statusConnection,
  DeviceController.unblockHistorySync
);

routes.post(
  '/api/:session/archive-chat',
  verifyToken,
  statusConnection,
  DeviceController.archiveChat
);
routes.post(
  '/api/:session/archive-all-chats',
  verifyToken,
  statusConnection,
  DeviceController.archiveAllChats
);
routes.post(
  '/api/:session/clear-chat',
  verifyToken,
  statusConnection,
  DeviceController.clearChat
);
routes.post(
  '/api/:session/clear-all-chats',
  verifyToken,
  statusConnection,
  DeviceController.clearAllChats
);
routes.post(
  '/api/:session/delete-chat',
  verifyToken,
  statusConnection,
  DeviceController.deleteChat
);
routes.post(
  '/api/:session/delete-all-chats',
  verifyToken,
  statusConnection,
  DeviceController.deleteAllChats
);
routes.post(
  '/api/:session/delete-message',
  verifyToken,
  statusConnection,
  DeviceController.deleteMessage
);
// Account privacy and who can see the account's Status (WPP.privacy, not
// wrapped by WPPConnect Server itself).
routes.post(
  '/api/:session/privacy',
  verifyToken,
  statusConnection,
  PrivacyController.getPrivacySettings
);
routes.post(
  '/api/:session/privacy/set',
  verifyToken,
  statusConnection,
  PrivacyController.setPrivacySetting
);
routes.post(
  '/api/:session/privacy/status',
  verifyToken,
  statusConnection,
  PrivacyController.setStatusPrivacy
);
// WhatsApp's "Keep chats archived" (WAWebArchiveSettingSync in WhatsApp Web).
routes.get(
  '/api/:session/keep-chats-archived',
  verifyToken,
  statusConnection,
  PrivacyController.getKeepChatsArchived
);
routes.post(
  '/api/:session/keep-chats-archived',
  verifyToken,
  statusConnection,
  PrivacyController.setKeepChatsArchived
);
routes.post(
  '/api/:session/message-ack',
  verifyToken,
  statusConnection,
  DeviceController.getMessageAck
);
routes.post(
  '/api/:session/react-message',
  verifyToken,
  statusConnection,
  DeviceController.reactMessage
);
routes.get(
  '/api/:session/meta-ai-terms',
  verifyToken,
  statusConnection,
  DeviceController.getMetaAiTerms
);
routes.post(
  '/api/:session/meta-ai-terms/accept',
  verifyToken,
  statusConnection,
  DeviceController.acceptMetaAiTerms
);
routes.get(
  '/api/:session/send-capabilities',
  verifyToken,
  statusConnection,
  DeviceController.getSendCapabilities
);
routes.post(
  '/api/:session/forward-messages',
  verifyToken,
  statusConnection,
  DeviceController.forwardMessages
);
routes.post(
  '/api/:session/mark-unseen',
  verifyToken,
  statusConnection,
  DeviceController.markUnseenMessage
);
routes.post(
  '/api/:session/pin-chat',
  verifyToken,
  statusConnection,
  DeviceController.pinChat
);
routes.post(
  '/api/:session/contact-vcard',
  verifyToken,
  statusConnection,
  DeviceController.sendContactVcard
);
routes.post(
  '/api/:session/send-mute',
  verifyToken,
  statusConnection,
  DeviceController.sendMute
);
routes.post(
  '/api/:session/send-seen',
  verifyToken,
  statusConnection,
  DeviceController.sendSeen
);
routes.post(
  '/api/:session/chat-state',
  verifyToken,
  statusConnection,
  DeviceController.setChatState
);
routes.post(
  '/api/:session/temporary-messages',
  verifyToken,
  statusConnection,
  DeviceController.setTemporaryMessages
);
routes.post(
  '/api/:session/typing',
  verifyToken,
  statusConnection,
  DeviceController.setTyping
);
routes.post(
  '/api/:session/recording',
  verifyToken,
  statusConnection,
  DeviceController.setRecording
);
routes.post(
  '/api/:session/star-message',
  verifyToken,
  statusConnection,
  DeviceController.starMessage
);
routes.get(
  '/api/:session/reactions/:id',
  verifyToken,
  statusConnection,
  DeviceController.getReactions
);
routes.get(
  '/api/:session/votes/:id',
  verifyToken,
  statusConnection,
  DeviceController.getVotes
);
routes.post(
  '/api/:session/reject-call',
  verifyToken,
  statusConnection,
  DeviceController.rejectCall
);

routes.post(
  '/api/:session/call/accept',
  verifyToken,
  statusConnection,
  CallController.acceptCall
);
routes.post(
  '/api/:session/call/audio/enable',
  verifyToken,
  statusConnection,
  CallController.enableCallAudio
);
routes.post(
  '/api/:session/call/reject',
  verifyToken,
  statusConnection,
  CallController.rejectCall
);
routes.post(
  '/api/:session/call/end',
  verifyToken,
  statusConnection,
  CallController.endCall
);
routes.post(
  '/api/:session/call/ensure-ended',
  verifyToken,
  statusConnection,
  CallController.ensureCallEnded
);
routes.post(
  '/api/:session/call/status',
  verifyToken,
  statusConnection,
  CallController.callStatus
);
routes.post(
  '/api/:session/call/mute',
  verifyToken,
  statusConnection,
  CallController.muteCall
);
routes.post(
  '/api/:session/call/upgrade-video',
  verifyToken,
  statusConnection,
  CallController.upgradeCallToVideo
);
routes.post(
  '/api/:session/call/offer',
  verifyToken,
  statusConnection,
  CallController.offerCall
);
routes.post(
  '/api/:session/call/group/offer',
  verifyToken,
  statusConnection,
  CallController.offerGroupCall
);
routes.get(
  '/api/:session/call/diagnostics',
  verifyToken,
  statusConnection,
  CallController.callDiagnostics
);
routes.post('/api/:session/call/group/ongoing', verifyToken, statusConnection,
  CallController.ongoingGroupCall);
routes.post('/api/:session/call/ongoing', verifyToken, statusConnection,
  CallController.ongoingCalls);
routes.post('/api/:session/call/participants', verifyToken, statusConnection,
  CallController.callParticipants);
routes.post('/api/:session/call/group/join', verifyToken, statusConnection,
  CallController.joinGroupCall);
routes.post('/api/:session/call/add-participants', verifyToken, statusConnection,
  CallController.addCallParticipants);
routes.post('/api/:session/call/link/create', verifyToken, statusConnection,
  CallController.createCallLink);
routes.post('/api/:session/call/link/join', verifyToken, statusConnection,
  CallController.joinCallLink);
routes.post('/api/:session/call/link/waiting-room', verifyToken, statusConnection,
  CallController.callLinkWaitingRoom);
routes.post('/api/:session/call/link/admit', verifyToken, statusConnection,
  CallController.admitCallLinkPerson);

// Catalog
routes.get(
  '/api/:session/get-products',
  verifyToken,
  statusConnection,
  CatalogController.getProducts
);
routes.get(
  '/api/:session/get-product-by-id',
  verifyToken,
  statusConnection,
  CatalogController.getProductById
);
routes.post(
  '/api/:session/add-product',
  verifyToken,
  statusConnection,
  CatalogController.addProduct
);
routes.post(
  '/api/:session/edit-product',
  verifyToken,
  statusConnection,
  CatalogController.editProduct
);
routes.post(
  '/api/:session/del-products',
  verifyToken,
  statusConnection,
  CatalogController.delProducts
);
routes.post(
  '/api/:session/change-product-image',
  verifyToken,
  statusConnection,
  CatalogController.changeProductImage
);
routes.post(
  '/api/:session/add-product-image',
  verifyToken,
  statusConnection,
  CatalogController.addProductImage
);
routes.post(
  '/api/:session/remove-product-image',
  verifyToken,
  statusConnection,
  CatalogController.removeProductImage
);
routes.get(
  '/api/:session/get-collections',
  verifyToken,
  statusConnection,
  CatalogController.getCollections
);
routes.post(
  '/api/:session/create-collection',
  verifyToken,
  statusConnection,
  CatalogController.createCollection
);
routes.post(
  '/api/:session/edit-collection',
  verifyToken,
  statusConnection,
  CatalogController.editCollection
);
routes.post(
  '/api/:session/del-collection',
  verifyToken,
  statusConnection,
  CatalogController.deleteCollection
);
routes.post(
  '/api/:session/send-link-catalog',
  verifyToken,
  statusConnection,
  CatalogController.sendLinkCatalog
);
routes.post(
  '/api/:session/set-product-visibility',
  verifyToken,
  statusConnection,
  CatalogController.setProductVisibility
);
// Carts and orders (WinZapp's own: commerceController.ts). The cart is the
// buyer's; accepting, declining and updating an order are a business
// account's. Creating an order for a customer (send-order-message) and the
// business's own cart setting (set-cart-enabled) are the upstream routes.
routes.get('/api/:session/commerce/account', verifyToken, statusConnection, CommerceController.account);
routes.get('/api/:session/commerce/catalog/:chatId', verifyToken, statusConnection, CommerceController.catalog);
routes.get('/api/:session/commerce/cart/:chatId', verifyToken, statusConnection, CommerceController.cart);
routes.post('/api/:session/commerce/cart/:chatId/set', verifyToken, statusConnection, CommerceController.cartSet);
routes.post('/api/:session/commerce/cart/:chatId/remove', verifyToken, statusConnection,
  CommerceController.cartRemove);
routes.post('/api/:session/commerce/cart/:chatId/clear', verifyToken, statusConnection,
  CommerceController.cartClear);
routes.post('/api/:session/commerce/cart/:chatId/submit', verifyToken, statusConnection,
  CommerceController.cartSubmit);
routes.get('/api/:session/commerce/order/:messageId', verifyToken, statusConnection, CommerceController.order);
routes.post('/api/:session/commerce/order/:messageId/accept', verifyToken, statusConnection,
  CommerceController.orderAccept);
routes.post('/api/:session/commerce/order/:messageId/decline', verifyToken, statusConnection,
  CommerceController.orderDecline);
routes.post('/api/:session/commerce/order/:messageId/status', verifyToken, statusConnection,
  CommerceController.orderUpdate);
// The buyer's "Confirm order info" for an order a seller created, when it is
// paid outside the app (orderConfirmController.ts).
routes.get('/api/:session/commerce/order-details/:messageId', verifyToken, statusConnection,
  OrderConfirmController.readBuyerOrder);
routes.post('/api/:session/commerce/order-details/:messageId/confirm', verifyToken, statusConnection,
  OrderConfirmController.confirmBuyerOrder);
// What the contact information window shows beyond /contact/:phone
// (contactDetailsController.ts).
routes.get('/api/:session/contact-details/:contactId', verifyToken, statusConnection,
  ContactDetailsController.contactDetails);
// Its two actions: the security code and the report (contactSafetyController.ts).
routes.get('/api/:session/security-code/:contactId', verifyToken, statusConnection,
  ContactSafetyController.securityCode);
routes.post('/api/:session/report-contact', verifyToken, statusConnection,
  ContactSafetyController.reportContact);
// The members' tags of a group, and one's own (memberTagsController.ts).
routes.get('/api/:session/member-tags/:groupId', verifyToken, statusConnection,
  MemberTagsController.memberTags);
routes.post('/api/:session/member-tags/:groupId/mine', verifyToken, statusConnection,
  MemberTagsController.setMemberTag);
// A button of a business's message, answered the way WhatsApp Web does
// (buttonReplyController.ts).
routes.post('/api/:session/reply-button/:messageId', verifyToken, statusConnection,
  ButtonReplyController.replyToButton);
routes.post(
  '/api/:session/set-cart-enabled',
  verifyToken,
  statusConnection,
  CatalogController.updateCartEnabled
);

// Status
routes.post(
  '/api/:session/send-text-storie',
  verifyToken,
  statusConnection,
  StatusController.sendTextStorie
);
routes.post(
  '/api/:session/send-image-storie',
  upload.single('file'),
  verifyToken,
  statusConnection,
  StatusController.sendImageStorie
);
routes.post(
  '/api/:session/send-video-storie',
  upload.single('file'),
  verifyToken,
  statusConnection,
  StatusController.sendVideoStorie
);
routes.get(
  '/api/:session/statuses',
  verifyToken,
  statusConnection,
  StatusController.getStatuses
);
// Delete one of the account's own statuses for everyone who received it
// (statusDeleteController.ts).
routes.post(
  '/api/:session/status/:statusId/delete',
  verifyToken,
  statusConnection,
  StatusDeleteController.deleteStatus
);
// Who viewed one of the account's own posted statuses, and when
// (statusViewersController.ts).
routes.get(
  '/api/:session/status/:statusId/viewers',
  verifyToken,
  statusConnection,
  StatusViewersController.statusViewers
);

// A contact's status was seen: the READ receipt of the status, so the phone no
// longer shows it as unread (statusSeenController.ts).
routes.post(
  '/api/:session/status/:statusId/seen',
  verifyToken,
  statusConnection,
  StatusSeenController.statusSeen
);

// Labels
routes.post(
  '/api/:session/add-new-label',
  verifyToken,
  statusConnection,
  LabelsController.addNewLabel
);
routes.post(
  '/api/:session/add-or-remove-label',
  verifyToken,
  statusConnection,
  LabelsController.addOrRemoveLabels
);
routes.get(
  '/api/:session/get-all-labels',
  verifyToken,
  statusConnection,
  LabelsController.getAllLabels
);
routes.put(
  '/api/:session/delete-all-labels',
  verifyToken,
  statusConnection,
  LabelsController.deleteAllLabels
);
routes.put(
  '/api/:session/delete-label/:id',
  verifyToken,
  statusConnection,
  LabelsController.deleteLabel
);

// Contact
routes.get(
  '/api/:session/check-number-status/:phone',
  verifyToken,
  statusConnection,
  DeviceController.checkNumberStatus
);
routes.get(
  '/api/:session/all-contacts',
  verifyToken,
  statusConnection,
  DeviceController.getAllContacts
);
routes.get(
  '/api/:session/contact/:phone',
  verifyToken,
  statusConnection,
  DeviceController.getContact
);
routes.get(
  '/api/:session/contact/pn-lid/:pnLid',
  verifyToken,
  statusConnection,
  ContactController.getContactPnLid
);
routes.get(
  '/api/:session/profile/:phone',
  verifyToken,
  statusConnection,
  DeviceController.getNumberProfile
);
routes.get(
  '/api/:session/profile-pic/:phone',
  verifyToken,
  statusConnection,
  DeviceController.getProfilePicFromServer
);
routes.get(
  '/api/:session/profile-status/:phone',
  verifyToken,
  statusConnection,
  DeviceController.getStatus
);

// Blocklist
routes.get(
  '/api/:session/blocklist',
  verifyToken,
  statusConnection,
  DeviceController.getBlockList
);
routes.post(
  '/api/:session/block-contact',
  verifyToken,
  statusConnection,
  DeviceController.blockContact
);
routes.post(
  '/api/:session/unblock-contact',
  verifyToken,
  statusConnection,
  DeviceController.unblockContact
);

// Contacts that WhatsApp syncs to the phone's address book (WPP.contact.save
// / .remove, which neither wppconnect nor this server exposed).
routes.post(
  '/api/:session/save-contact',
  verifyToken,
  statusConnection,
  ContactSaveController.saveContact
);
// Deliberately WITHOUT statusConnection, like subscribe-presence above: its
// contact-validation pass answers 400 "O número X não existe." whenever
// checkNumberStatus() fails or errors, and a contact whose number has left
// WhatsApp is exactly one the user needs to be able to remove. The controller
// answers a missing or closed page itself (503 contact_not_available), and
// WPP.contact.remove says so when the number is not a contact.
routes.post(
  '/api/:session/remove-contact',
  verifyToken,
  ContactSaveController.removeContact
);

// Device
routes.get(
  '/api/:session/get-battery-level',
  verifyToken,
  statusConnection,
  DeviceController.getBatteryLevel
);
routes.get(
  '/api/:session/host-device',
  verifyToken,
  statusConnection,
  DeviceController.getHostDevice
);
routes.get(
  '/api/:session/get-phone-number',
  verifyToken,
  statusConnection,
  DeviceController.getPhoneNumber
);

// Profile
routes.post(
  '/api/:session/set-profile-pic',
  upload.single('file'),
  verifyToken,
  statusConnection,
  DeviceController.setProfilePic
);
routes.get(
  '/api/:session/my-profile',
  verifyToken,
  statusConnection,
  DeviceController.getMyProfile
);
routes.post(
  '/api/:session/profile-status',
  verifyToken,
  statusConnection,
  DeviceController.setProfileStatus
);
routes.post(
  '/api/:session/change-username',
  verifyToken,
  statusConnection,
  DeviceController.setProfileName
);

// Business
routes.post(
  '/api/:session/edit-business-profile',
  verifyToken,
  statusConnection,
  SessionController.editBusinessProfile
);
routes.get(
  '/api/:session/get-business-profiles-products',
  verifyToken,
  statusConnection,
  OrderController.getBusinessProfilesProducts
);
routes.get(
  '/api/:session/get-order-by-messageId/:messageId',
  verifyToken,
  statusConnection,
  OrderController.getOrderbyMsg
);
routes.get('/api/:secretkey/backup-sessions', (_req, res) =>
  res.status(410).json({
    message: 'Use POST /api/backup-sessions with the x-secret-key header.',
  })
);
routes.post('/api/backup-sessions', MiscController.backupAllSessions);
routes.post(
  '/api/:secretkey/restore-sessions',
  upload.single('file'),
  MiscController.restoreAllSessions
);
routes.get(
  '/api/:session/take-screenshot',
  verifyToken,
  MiscController.takeScreenshot
);
routes.post(
  '/api/:session/set-limit',
  verifyToken,
  statusConnection,
  MiscController.setLimit
);

// WinZapp's channels window: followed channels, the directory, one channel,
// follow, unfollow and mute (channelsPanelController.ts). Create, edit and
// delete are the upstream newsletter routes further down.
routes.post('/api/:session/channels/list', verifyToken, statusConnection,
  ChannelsPanelController.listChannels);
routes.post('/api/:session/channels/directory', verifyToken, statusConnection,
  ChannelsPanelController.channelDirectory);
routes.post('/api/:session/channels/info', verifyToken, statusConnection,
  ChannelsPanelController.channelInfo);
routes.post('/api/:session/channels/follow', verifyToken, statusConnection,
  ChannelsPanelController.followChannel);
routes.post('/api/:session/channels/unfollow', verifyToken, statusConnection,
  ChannelsPanelController.unfollowChannel);
routes.post('/api/:session/channels/mute', verifyToken, statusConnection,
  ChannelsPanelController.muteChannel);
routes.post('/api/:session/channels/pin', verifyToken, statusConnection,
  ChannelsPanelController.pinChannelUpdate);
routes.post('/api/:session/channels/reactions', verifyToken, statusConnection,
  ChannelsPanelController.setChannelReactions);
routes.post('/api/:session/channels/insights', verifyToken, statusConnection,
  ChannelsPanelController.channelInsights);
routes.post('/api/:session/channels/admin-profiles', verifyToken, statusConnection,
  ChannelsPanelController.setChannelAdminProfiles);
routes.post('/api/:session/channels/admins', verifyToken, statusConnection,
  ChannelsPanelController.channelAdmins);
routes.post('/api/:session/channels/admin-invite', verifyToken, statusConnection,
  ChannelsPanelController.inviteChannelAdmin);
routes.post('/api/:session/channels/admin-revoke', verifyToken, statusConnection,
  ChannelsPanelController.revokeChannelAdminInvite);
routes.post('/api/:session/channels/followers', verifyToken, statusConnection,
  ChannelsPanelController.channelFollowers);
routes.post('/api/:session/channels/admin-pending', verifyToken, statusConnection,
  ChannelsPanelController.channelPendingAdmins);
routes.post('/api/:session/channels/admin-demote', verifyToken, statusConnection,
  ChannelsPanelController.demoteChannelAdmin);
routes.post('/api/:session/channels/owner-change', verifyToken, statusConnection,
  ChannelsPanelController.changeChannelOwner);

//Communitys
// The account's communities, their admins and joined groups (WinZapp's own:
// see communityOverviewController.ts). The community actions below it are the
// upstream routes, used as they are, except promotion: the library's cannot
// promote anyone who is not an admin already (communityAdminController.ts).
routes.get(
  '/api/:session/communities',
  verifyToken,
  statusConnection,
  CommunityOverviewController.listCommunities
);
// One community with the groups the account is not in, asked of WhatsApp the
// way WhatsApp Web asks when the community is opened (a read).
routes.get(
  '/api/:session/community-subgroups/:communityId',
  verifyToken,
  statusConnection,
  CommunityOverviewController.refreshCommunity
);
// Join a group of the community the account is not in, or ask to when an
// admin has to approve; and withdraw that request (communityJoinController.ts).
routes.post(
  '/api/:session/community-subgroups/:communityId/:subgroupId/join',
  verifyToken,
  statusConnection,
  CommunityJoinController.joinSubgroup
);
routes.post(
  '/api/:session/community-subgroups/:communityId/:subgroupId/cancel-request',
  verifyToken,
  statusConnection,
  CommunityJoinController.cancelJoinRequest
);
routes.post(
  '/api/:session/community-admin/:communityId/promote',
  verifyToken,
  statusConnection,
  CommunityAdminController.promoteAdmin
);
routes.post(
  '/api/:session/create-community',
  verifyToken,
  statusConnection,
  CommunityController.createCommunity
);
routes.post(
  '/api/:session/deactivate-community',
  verifyToken,
  statusConnection,
  CommunityController.deactivateCommunity
);
routes.post(
  '/api/:session/add-community-subgroup',
  verifyToken,
  statusConnection,
  CommunityController.addSubgroupsCommunity
);
routes.post(
  '/api/:session/remove-community-subgroup',
  verifyToken,
  statusConnection,
  CommunityController.removeSubgroupsCommunity
);
routes.post(
  '/api/:session/promote-community-participant',
  verifyToken,
  statusConnection,
  CommunityController.promoteCommunityParticipant
);
routes.post(
  '/api/:session/demote-community-participant',
  verifyToken,
  statusConnection,
  CommunityController.demoteCommunityParticipant
);
routes.get(
  '/api/:session/community-participants/:id',
  verifyToken,
  statusConnection,
  CommunityController.getCommunityParticipants
);

routes.post(
  '/api/:session/newsletter',
  verifyToken,
  statusConnection,
  NewsletterController.createNewsletter
);
routes.put(
  '/api/:session/newsletter/:id',
  verifyToken,
  statusConnection,
  NewsletterController.editNewsletter
);

routes.delete(
  '/api/:session/newsletter/:id',
  verifyToken,
  statusConnection,
  NewsletterController.destroyNewsletter
);
routes.post(
  '/api/:session/mute-newsletter/:id',
  verifyToken,
  statusConnection,
  NewsletterController.muteNewsletter
);

routes.post('/api/:session/chatwoot', verifyToken, DeviceController.chatWoot);

// Api Doc
routes.use('/api-docs', swaggerUi.serve as any);
routes.get('/api-docs', swaggerUi.setup(swaggerDocument) as any);

//k8s
routes.get('/healthz', HealthCheck.healthz);
routes.get('/unhealthy', HealthCheck.unhealthy);

//Metrics Prometheus

routes.get('/metrics', prometheusRegister.metrics);

export default routes;
